#!/usr/bin/env python3
"""
Generate a targeted, one-page resume from:
  - detailed_history.md
  - resume_schema.json
  - resume.tex
  - job_description.md

Requires:
  pip install -r requirements.txt
  export OPENAI_API_KEY="..."

Compile with XeLaTeX. The model generates resume CONTENT as JSON; Python
handles validation, LaTeX rendering, and PDF compilation.
"""

from __future__ import annotations

import argparse
from datetime import date
import copy
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from openai import OpenAI


DEFAULT_MODEL = os.getenv("OPENAI_MODEL", "gpt-6.3-astra")
REQUIRED_TEMPLATE_TOKENS = [
    "{{FULL_NAME}}",
    "{{CONTACT_LINE}}",
    "{{SUMMARY}}",
    "{{EXPERIENCE}}",
    "{{SKILLS}}",
    "{{EDUCATION}}",
    "{{PUBLICATIONS}}",
]


def read_text(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"Required input file not found: {path}")
    return path.read_text(encoding="utf-8")


def resolve_local_refs(node: Any, root: dict[str, Any]) -> Any:
    """Inline local JSON Schema refs so the API receives a self-contained schema."""
    if isinstance(node, list):
        return [resolve_local_refs(x, root) for x in node]
    if not isinstance(node, dict):
        return node

    if "$ref" in node:
        ref = node["$ref"]
        if not ref.startswith("#/"):
            raise ValueError(f"Only local JSON Schema refs are supported: {ref}")
        target: Any = root
        for part in ref[2:].split("/"):
            target = target[part.replace("~1", "/").replace("~0", "~")]
        merged = copy.deepcopy(target)
        merged.update({k: v for k, v in node.items() if k != "$ref"})
        return resolve_local_refs(merged, root)

    return {k: resolve_local_refs(v, root) for k, v in node.items()}


def make_openai_strict_schema(original: dict[str, Any]) -> dict[str, Any]:
    """
    Convert the local validation schema to the stricter Structured Outputs subset.

    Local business rules (including exact role count/order) remain enforced by
    jsonschema and validate_business_rules() after the API response.
    """
    expanded = resolve_local_refs(original, original)

    def convert(node: Any) -> Any:
        if isinstance(node, list):
            return [convert(x) for x in node]
        if not isinstance(node, dict):
            return node

        result: dict[str, Any] = {}
        for key, value in node.items():
            if key in {
                "$schema", "$id", "$defs", "allOf", "contains",
                "minContains", "maxContains", "format",
            }:
                continue
            if key == "const":
                result["enum"] = [value]
                continue
            if key == "properties":
                result[key] = {name: convert(prop) for name, prop in value.items()}
                continue
            if key == "required":
                # Structured Outputs requires every declared property.
                continue
            result[key] = convert(value)

        node_type = result.get("type")
        if node_type == "object":
            props = result.get("properties", {})
            result["required"] = list(props.keys())
            result["additionalProperties"] = False

            # Preserve optionality in the source schema by making optional
            # fields required-but-nullable for Structured Outputs.
            source_props = node.get("properties", {})
            source_required = set(node.get("required", []))
            for prop_name, prop_schema in props.items():
                if prop_name not in source_required:
                    prop_type = prop_schema.get("type")
                    if isinstance(prop_type, str):
                        prop_schema["type"] = [prop_type, "null"]
                    elif isinstance(prop_type, list) and "null" not in prop_type:
                        prop_schema["type"] = prop_type + ["null"]
                    if "enum" in prop_schema and None not in prop_schema["enum"]:
                        prop_schema["enum"].append(None)

        return result

    converted = convert(expanded)
    converted.setdefault("additionalProperties", False)
    return converted


def parse_role_order(history: str) -> list[str]:
    """Read the required employment order from detailed_history.md."""
    match = re.search(
        r"^## Role Order\s*\n(.*?)(?=^## |\Z)",
        history,
        flags=re.MULTILINE | re.DOTALL,
    )

    if not match:
        raise ValueError("Missing '## Role Order' section in career history.")

    role_order = re.findall(
        r"^\s*[-*]\s+([a-zA-Z0-9_]+)\s*$",
        match.group(1),
        flags=re.MULTILINE,
    )

    if not role_order:
        raise ValueError("No role IDs found under '## Role Order'.")

    if len(role_order) != len(set(role_order)):
        raise ValueError("Duplicate role IDs found in Role Order.")

    return role_order


def validate_business_rules(
    data: dict[str, Any],
    role_order: list[str],
) -> None:
    roles = data.get("experience", [])
    role_ids = [role.get("role_id") for role in roles]

    if role_ids != role_order:
        raise ValueError(
            "Employment roles must appear in the required order. "
            f"Expected: {role_order}; received: {role_ids}"
        )

    if not all(role.get("bullets") is not None for role in roles):
        raise ValueError("Every employment role must include a bullets array.")


def remove_null_optional_fields(
    data: Any,
    schema: dict[str, Any],
) -> Any:
    """Convert API nulls for optional fields into omitted JSON properties."""
    if isinstance(data, list):
        item_schema = schema.get("items", {})
        return [
            remove_null_optional_fields(item, item_schema)
            for item in data
        ]

    if not isinstance(data, dict):
        return data

    properties = schema.get("properties", {})
    required = set(schema.get("required", []))

    for key in list(data.keys()):
        if data[key] is None and key not in required:
            del data[key]
        elif key in properties:
            data[key] = remove_null_optional_fields(
                data[key], properties[key]
            )

    return data


def validate_resume(
        data: dict[str, Any], 
        schema: dict[str, Any],
        role_order: list[str]
    ) -> None:
    errors = sorted(
        Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(data),
        key=lambda err: list(err.absolute_path),
    )
    if errors:
        messages = []
        for err in errors[:20]:
            location = ".".join(str(part) for part in err.absolute_path) or "<root>"
            messages.append(f"- {location}: {err.message}")
        raise ValueError("Resume JSON failed schema validation:\n" + "\n".join(messages))
    validate_business_rules(data, role_order)


SYSTEM_PROMPT = """You are an expert resume strategist and editor.
Create a targeted, truthful resume using ONLY the supplied career history as the
source of factual claims.

Rules:
- Do not invent employers, dates, titles, responsibilities, technologies, metrics,
  credentials, publications, or outcomes.
- You may rewrite and prioritize accomplishments, but preserve their factual meaning.
- Include every historical employment role exactly once, in the required order.
  Less relevant roles may have zero bullets, but the roles themselves must remain.
- Select only skills supported by the career history and relevant to the job.
- Keep the summary concise and specific to the target role.
- Preserve contact, education, certification, and publication facts accurately.
- Every experience bullet must include source_refs pointing to identifiable
  headings or bullet content in detailed_history.md. Use concise, human-readable
  references such as "Work Experience > Principal Data Scientist > bullet 3".
- Do not add LaTeX, Markdown fences, commentary, or a selection report.
- If the job description requests something not supported by the history, do not
  claim it. Prefer omission over speculation.
- Optimize for a readable one-page resume, but do not omit required sections or roles.
  The local renderer and page-count check will determine whether it fits."""


def generate_resume(
    client: OpenAI,
    model: str,
    history: str,
    job_description: str,
    schema: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    api_schema = make_openai_strict_schema(schema)
    prompt = f"""Create the targeted resume JSON.

        TARGET JOB DESCRIPTION
        ----------------------
        {job_description}

        MASTER CAREER HISTORY (the only factual source)
        -----------------------------------------------
        {history}

        Return one JSON object matching the supplied structured-output schema.
        The schema is named targeted_resume. Use null for optional values that are
        not present in the career history. Do not use placeholder text.
        """
    response = client.responses.create(
        model=model,
        instructions=SYSTEM_PROMPT,
        input=prompt,
        text={
            "format": {
                "type": "json_schema",
                "name": "targeted_resume",
                "strict": True,
                "schema": api_schema,
            }
        },
    )

    if getattr(response, "status", None) != "completed":
        details = getattr(response, "incomplete_details", None)
        raise RuntimeError(
            f"OpenAI response did not complete (status={response.status}; "
            f"details={details})."
        )

    output_text = getattr(response, "output_text", None)
    if not output_text:
        raise RuntimeError("The API returned no text output. Check for refusal or truncation.")

    data = json.loads(output_text)
    usage = getattr(response, "usage", None)
    usage_summary = None
    if usage:
        usage_summary = {
            "input_tokens": getattr(usage, "input_tokens", None),
            "output_tokens": getattr(usage, "output_tokens", None),
            "total_tokens": getattr(usage, "total_tokens", None),
        }
    return data, usage_summary


def latex_escape(value: Any) -> str:
    """Escape plain text for safe insertion into LaTeX."""
    if value is None:
        return ""
    text = str(value)
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(char, char) for char in text)


def latex_url(url: str) -> str:
    # URLs are passed as the URL argument to hyperref, not ordinary text.
    return url.replace("\\", "").replace("{", "").replace("}", "").replace("%", r"\%")


def contact_line(contact: dict[str, Any]) -> str:
    parts = []
    if contact.get("location"):
        parts.append(latex_escape(contact["location"]))
    if contact.get("phone"):
        parts.append(latex_escape(contact["phone"]))
    if contact.get("email"):
        email = latex_url(contact["email"])
        parts.append(r"\href{mailto:" + email + "}{" + latex_escape(contact["email"]) + "}")
    if contact.get("linkedin"):
        label = "LinkedIn"
        url = contact["linkedin"]
        if not re.match(r"^https?://", url):
            url = "https://" + url
        parts.append(r"\href{" + latex_url(url) + "}{" + label + "}")
    if contact.get("github"):
        url = contact["github"]
        if not re.match(r"^https?://", url):
            url = "https://" + url
        parts.append(r"\href{" + latex_url(url) + "}{GitHub}")
    if contact.get("website"):
        url = contact["website"]
        if not re.match(r"^https?://", url):
            url = "https://" + url
        parts.append(r"\href{" + latex_url(url) + "}{Website}")
    return r" \textbar{} ".join(parts)


def render_experience(experience: list[dict[str, Any]]) -> str:
    chunks = []
    for role in experience:
        date_range = f"{role['start_date']} -- {role['end_date']}"
        location = role.get("location") or ""
        chunks.append(
            r"\resumeRole{"
            + latex_escape(role["job_title"])
            + "}{"
            + latex_escape(role["company"])
            + "}{"
            + latex_escape(date_range)
            + "}{"
            + latex_escape(location)
            + "}"
        )
        bullets = role.get("bullets", [])
        if bullets:
            chunks.append(r"\resumeBulletListStart")
            for bullet in bullets:
                chunks.append(r"\resumeBullet{" + latex_escape(bullet["text"]) + "}")
            chunks.append(r"\resumeBulletListEnd")
        else:
            chunks.append(r"\vspace{2pt}")
    return "\n".join(chunks)


def render_skills(skills: list[dict[str, Any]]) -> str:
    lines = []
    for group in skills:
        values = ", ".join(latex_escape(item) for item in group["items"])
        lines.append(r"\skillLine{" + latex_escape(group["category"]) + "}{" + values + "}")
    return "\n".join(lines)


def render_education(data: dict[str, Any]) -> str:
    lines = []
    for item in data.get("education", []):
        left = r"\textbf{" + latex_escape(item["credential"]) + "}"
        details = []
        if item.get("field"):
            details.append(latex_escape(item["field"]))
        details.append(latex_escape(item["institution"]))
        right = ", ".join(x for x in details if x)
        if item.get("date"):
            right += " (" + latex_escape(item["date"]) + ")"
        if item.get("details"):
            right += r"\\ " + latex_escape(item["details"])
        lines.append(left + r" -- " + right + r"\\[-1pt]")

    certifications = data.get("certifications", [])
    if certifications:
        certs = []
        for cert in certifications:
            label = latex_escape(cert["name"])
            if cert.get("issuer"):
                label += " (" + latex_escape(cert["issuer"]) + ")"
            if cert.get("date"):
                label += ", " + latex_escape(cert["date"])
            certs.append(label)
        lines.append(r"\textbf{Certifications:} " + "; ".join(certs))
    return "\n".join(lines)


def render_publications(publications: list[dict[str, Any]]) -> str:
    lines = []
    for pub in publications:
        title = latex_escape(pub["title"])
        if pub.get("url"):
            url = latex_url(pub["url"])
            title = r"\href{" + url + "}{" + title + "}"
        details = []
        if pub.get("venue"):
            details.append(latex_escape(pub["venue"]))
        if pub.get("date"):
            details.append(latex_escape(pub["date"]))
        suffix = " (" + ", ".join(details) + ")" if details else ""
        lines.append(r"\textbullet{} " + title + suffix + r"\\")
    return "\n".join(lines)


def font_size_commands(scale: float) -> str:
    """Scale the template's primary font sizes proportionally."""
    sizes = {
        "small": (9.0, 10.5),
        "large": (12.0, 14.0),
    }

    commands = []
    for name, (size, leading) in sizes.items():
        scaled_size = size * scale
        scaled_leading = leading * scale
        commands.append(
            f"\\renewcommand{{\\{name}}}"
            f"{{\\fontsize{{{scaled_size:.2f}pt}}"
            f"{{{scaled_leading:.2f}pt}}\\selectfont}}"
        )

    return "\n".join(commands)


def render_latex(template: str, data: dict[str, Any], font_scale: float = 1.0) -> str:
    replacements = {
        "{{FULL_NAME}}": latex_escape(data["contact"]["full_name"]),
        "{{CONTACT_LINE}}": contact_line(data["contact"]),
        "{{SUMMARY}}": latex_escape(data["summary"]),
        "{{EXPERIENCE}}": render_experience(data["experience"]),
        "{{SKILLS}}": render_skills(data["skills"]),
        "{{EDUCATION}}": render_education(data),
        "{{PUBLICATIONS}}": render_publications(data["publications"]),
        "{{FONT_SIZE_COMMANDS}}": font_size_commands(font_scale),
    }

    rendered = template
    for token, value in replacements.items():
        rendered = rendered.replace(token, value)

    leftovers = [token for token in REQUIRED_TEMPLATE_TOKENS if token in rendered]
    if leftovers:
        raise ValueError(f"Unreplaced LaTeX template tokens: {leftovers}")
    return rendered


def compile_pdf(tex_path: Path, output_dir: Path) -> tuple[Path, int]:
    tex_path = tex_path.resolve()
    output_dir = output_dir.resolve()
    xelatex = shutil.which("xelatex")
    if not xelatex:
        raise RuntimeError(
            "xelatex was not found. Install a TeX distribution with XeLaTeX "
            "(for macOS, MacTeX is a common option)."
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    command = [
        xelatex,
        "-interaction=nonstopmode",
        "-halt-on-error",
        f"-output-directory={output_dir}",
        str(tex_path),
    ]
    for _ in range(2):
        result = subprocess.run(
            command, cwd=tex_path.parent, capture_output=True, text=True
        )
        if result.returncode != 0:
            log_path = output_dir / (tex_path.stem + ".log")
            tail = ""
            if log_path.exists():
                tail = "\n".join(log_path.read_text(errors="replace").splitlines()[-35:])
            raise RuntimeError(
                "XeLaTeX compilation failed.\n"
                + (tail or result.stderr[-5000:] or result.stdout[-5000:])
            )

    pdf_path = output_dir / (tex_path.stem + ".pdf")
    if not pdf_path.exists():
        raise RuntimeError(f"XeLaTeX completed but PDF was not found: {pdf_path}")

    pdfinfo = shutil.which("pdfinfo")
    if not pdfinfo:
        raise RuntimeError(
            "PDF was compiled, but pdfinfo is unavailable for page-count validation. "
            "Install Poppler (e.g. brew install poppler) and rerun."
        )
    info = subprocess.run([pdfinfo, str(pdf_path)], capture_output=True, text=True)
    if info.returncode != 0:
        raise RuntimeError(f"Could not inspect generated PDF: {info.stderr}")
    match = re.search(r"^Pages:\s+(\d+)", info.stdout, flags=re.MULTILINE)
    if not match:
        raise RuntimeError("Could not determine the generated PDF page count.")
    pages = int(match.group(1))
    return pdf_path, pages


def filename_part(value: str) -> str:
    """Convert a company or role name into a filesystem-safe filename part."""
    value = re.sub(r"[^A-Za-z0-9]+", "_", value.strip())
    return value.strip("_")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate a targeted one-page resume using the OpenAI API."
    )
    parser.add_argument("--history", type=Path, default=Path("detailed_history.md"))
    parser.add_argument("--schema", type=Path, default=Path("resume_schema.json"))
    parser.add_argument("--template", type=Path, default=Path("resume.tex"))
    parser.add_argument("--job", type=Path, default=Path("job_description.md"))
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument(
        "--auto-fit",
        action="store_true",
        help="Incrementally reduce font size until the PDF fits on one page."
    )
    parser.add_argument(
        "--min-font-scale",
        type=float,
        default=0.92,
        help="Smallest permitted font scale (default: 0.92)."
    )
    parser.add_argument(
        "--font-step",
        type=float,
        default=0.02,
        help="Font scale reduction per attempt (default: 0.02)."
    )
    parser.add_argument(
        "--no-compile", action="store_true",
        help="Generate and validate JSON/LaTeX but do not run XeLaTeX."
    )
    args = parser.parse_args()

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Export it in your shell before running."
        )

    history = read_text(args.history)
    role_order = parse_role_order(history)
    job_description = read_text(args.job)
    template = read_text(args.template)
    schema = json.loads(read_text(args.schema))

    client = OpenAI(api_key=api_key)
    print(f"Generating resume with model: {args.model}")
    resume_data, usage = generate_resume(
        client, args.model, history, job_description, schema
    )
    resume_data = remove_null_optional_fields(resume_data, schema)
    validate_resume(resume_data, schema, role_order)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    json_path = args.output_dir / "resume.json"
    json_path.write_text(
        json.dumps(resume_data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    target = resume_data["target"]

    resume_filename = "_".join([
        filename_part(target["company"]),
        filename_part(target["job_title"]),
        date.today().isoformat(),
    ])

    tex_path = args.output_dir / f"{resume_filename}.{DEFAULT_MODEL}.tex"

    if args.auto_fit:
        if not 0 < args.min_font_scale <= 1:
            raise ValueError("--min-font-scale must be gt 0 and lte 1")
        if args.font_step <= 0:
            raise ValueError("--font-step must be gt 0")

        scales = []
        scale = 1.0

        while scale > args.min_font_scale:
            scales.append(round(scale, 4))
            scale -= args.font_step

        scales.append(args.min_font_scale)

        for scale in scales:
            print(f"Checking PDF at {scale:.0%} font scale...")

    
            tex_path.write_text(
                render_latex(template, resume_data, font_scale=scale),
                  encoding="utf-8"
            )
            pdf_path, pages = compile_pdf(tex_path, args.output_dir)

            if pages == 1:
                print(f"One-page PDF: {pdf_path}")
                print(f"Final font scale: {scale:.0%}")
                break
            else:
                raise RuntimeError(
                    f"Resume still exceeds one page at the minimum "
                    f"font scale ({args.min_font_scale:.0%}). "
                    "Consider revising content or template spacing."
                )
    else:
        tex_path.write_text(
            render_latex(template, resume_data),
            encoding="utf-8",
        )

        pdf_path, pages = compile_pdf(tex_path, args.output_dir)

        if pages != 1:
            raise RuntimeError(
                f"Generated resume is {pages} pages. "
                "Try --auto-fit or revise content/spacing."
            )

        print(f"One-page PDF: {pdf_path}")

    print(f"Validated JSON: {json_path}")
    print(f"Rendered LaTeX: {tex_path}")
    if usage:
        print("API token usage: " + json.dumps(usage))

    if not args.no_compile:
        pdf_path = compile_pdf(tex_path, args.output_dir)
        print(f"One-page PDF: {pdf_path}")
    else:
        print("PDF compilation skipped (--no-compile).")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
