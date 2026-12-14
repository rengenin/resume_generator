# AI-Powered Resume Generator

Generate a targeted, one-page PDF resume from a comprehensive career history and a job description. The project uses the OpenAI API to select and rewrite relevant experience, a JSON Schema to constrain the generated content, and a LaTeX template to produce the final PDF.

The goal is to maintain **one complete career history** and generate a tailored resume for each application—without manually maintaining multiple resume versions.

## How it works

1. Read your master career history, JSON Schema, LaTeX template, and target job description.
2. Send the relevant content and instructions to the OpenAI API.
3. Generate structured resume content as JSON.
4. Validate the response against the JSON Schema and project-specific rules.
5. Render the validated content into the LaTeX template.
6. Compile and verify the PDF, including the one-page requirement.

The model may reorganize and rephrase your experience to emphasize relevance, but it must not invent accomplishments, technologies, credentials, or metrics. Generated accomplishment bullets include source references to help you trace them back to your career history.

## Requirements

- Python 3.11 or later (use the version specified by the project if `pyproject.toml` sets one)
- [Poetry](https://python-poetry.org/)
- An OpenAI API key
- XeLaTeX
- `pdfinfo` (provided by Poppler)

### macOS dependencies

Install Poetry if it is not already installed. Install MacTeX for XeLaTeX and Poppler for `pdfinfo`:

```bash
brew install --cask mactex
brew install poppler
```

Make sure `xelatex` and `pdfinfo` are available on your `PATH`. You may need to restart your terminal after installing MacTeX.

## Installation

Clone the repository and install the project dependencies with Poetry:

```bash
git clone https://github.com/<your-account>/<your-repository>.git
cd <your-repository>
poetry install
```

Set your API key in the shell. Do not commit it to the repository or place it directly in source code:

```bash
export OPENAI_API_KEY="your-api-key"
```

Optionally select a model supported by your OpenAI API account:

```bash
export OPENAI_MODEL="your-model"
```

If `OPENAI_MODEL` is not set, the script uses the default configured in the project.

## Project layout

The default command expects the project files in this structure:

```text
resume-generator/
├── master/
│   └── detailed_history.md
├── schemas/
│   └── resume_schema.json
├── templates/
│   └── resume.tex
├── job_descriptions/
│   └── example_role.md
├── generate_resume.py
├── pyproject.toml
└── poetry.lock
```

Generated files are written to the output directory:

```text
output/
├── resume.json
├── targeted_resume.tex
└── targeted_resume.pdf
```

Keep your personal `master/detailed_history.md` out of public repositories. Start with `master/detailed_history.example.md` (or the provided example history file), copy it to `master/detailed_history.md`, and replace the placeholders with your own information. Do not commit your personal history or generated resumes unless you explicitly intend to publish them.

## Prepare your career history

Your career history is the source of truth. Make it comprehensive; it is not constrained by resume length. Include the context needed to understand what you did, why it mattered, and what changed as a result.

At minimum, organize it into these sections:

- Contact information
- Professional profiles
- Role order
- Work experience
- Skills
- Education
- Certifications
- Publications

### Example `detailed_history.md`

This is a shortened structural example. Replace the placeholders with your own information and add or remove roles as needed.

```markdown
# Contact

- **Full name:** [Your Name]
- **Location:** [City, State]
- **Phone:** [Phone Number]
- **Email:** [Email Address]
- **LinkedIn:** [LinkedIn URL]
- **GitHub:** [GitHub URL]
- **Website:** [Personal Website]

# Profiles

## [Professional Profile]

[Describe your background, expertise, and strengths.]

# Role Order

<!-- List every role in the order it should appear on the resume.
     Each ID must be unique and match the Role ID in its work-history section. -->

- role_current
- role_previous
- role_earlier

# Work Experience

### [Current Job Title]

**Role ID:** `role_current`

*[Company Name] | [Start Date] – [End Date]*

- [Describe an accomplishment, including your contribution and outcome.]
- [Describe a project, relevant technical context, and measurable impact.]

### [Previous Job Title]

**Role ID:** `role_previous`

*[Company Name] | [Start Date] – [End Date]*

- [Describe an accomplishment or responsibility.]

### [Earlier Job Title]

**Role ID:** `role_earlier`

*[Company Name] | [Start Date] – [End Date]*

- [Describe an accomplishment or responsibility.]

# Skills

## Languages

[Languages]

## AI and Machine Learning

[Frameworks, methods, and technologies]

## Data Science and Analytics

[Methods, tools, and techniques]

## Data Engineering and Infrastructure

[Platforms, databases, and infrastructure]

## Tools and Frameworks

[Other relevant tools]

## Leadership

[Leadership and organizational capabilities]

## Domain Expertise

[Industry and business expertise]

# Education

## [Degree]

[Institution], [Year]

# Certifications

- [Certification] — [Issuing Organization], [Year]

# Publications

- [Author(s)], **[Title]**, *[Publication or Venue]*, [Year]
```

### Role IDs and ordering

The `Role Order` section is important:

- Include every employment role you want represented.
- Use a unique ID for each role.
- Repeat that exact ID in the role's `**Role ID:**` field.
- List roles in the order they should appear, typically reverse chronological.
- Add or remove role IDs and work-history sections together.

The JSON Schema deliberately does not hardcode a particular person's role IDs or role count. The Python business-rule validation compares the generated experience entries with the IDs and order parsed from your history file.

## Prepare the job description

Save the job description as a Markdown or text file. Include the complete description when possible, including responsibilities, required qualifications, preferred qualifications, and information about the company or team that helps explain the role.

Example: `job_descriptions/example_role.md`

```markdown
# [Job Title] — [Company]

## About the role

[Paste the role overview.]

## Responsibilities

- [Responsibility]
- [Responsibility]

## Required qualifications

- [Qualification]
- [Qualification]

## Preferred qualifications

- [Preferred qualification]
```

## JSON Schema

`schemas/resume_schema.json` defines the structure of the model's output. It validates the required top-level sections and the structure of each experience entry, accomplishment, skill category, education item, certification, and publication.

The schema is intentionally reusable. It does not contain a fixed list of role IDs or require exactly six jobs. Instead, role IDs are validated against the `Role Order` section in your own `detailed_history.md` by the Python business rules.

### Example schema excerpt

The following excerpt illustrates the flexible experience definition. The repository's `resume_schema.json` is the complete schema and should remain the source of truth.

```json
{
  "experience": {
    "type": "array",
    "minItems": 1,
    "items": {
      "type": "object",
      "required": [
        "role_id",
        "job_title",
        "company",
        "start_date",
        "end_date",
        "bullets"
      ],
      "properties": {
        "role_id": {
          "type": "string",
          "minLength": 1,
          "pattern": "^[A-Za-z0-9_]+$"
        },
        "job_title": {
          "type": "string",
          "minLength": 1
        },
        "company": {
          "type": "string",
          "minLength": 1
        },
        "start_date": {
          "type": "string",
          "minLength": 1
        },
        "end_date": {
          "type": "string",
          "minLength": 1
        },
        "bullets": {
          "type": "array",
          "items": {
            "$ref": "#/$defs/accomplishment"
          }
        }
      }
    }
  }
}
```

Each accomplishment includes its resume-ready text and one or more references back to the master history. For example:

```json
{
  "text": "Built and deployed a predictive model that improved [measurable outcome].",
  "source_refs": [
    "role_current: accomplishment 2"
  ]
}
```

Do not edit the schema just to add your own role IDs. If you change the output structure, update the schema, generation instructions, and Python renderer/validation together.

## Generate a resume

From the repository root, run:

```bash
poetry run python generate_resume.py \
  --history master/detailed_history.md \
  --schema schemas/resume_schema.json \
  --template templates/resume.tex \
  --job job_descriptions/example_role.md \
  --output-dir output
```

The script reads all four inputs, calls the OpenAI API, validates the structured response, renders the LaTeX document, and compiles the PDF.

Expected outputs:

- `output/resume.json` — generated structured resume content
- `output/targeted_resume.tex` — rendered LaTeX source
- `output/targeted_resume.pdf` — final resume PDF

The PDF must compile successfully and satisfy the project's one-page validation. Review the PDF for accuracy, readability, and formatting before using it.

### Optional: generate without compiling

If supported by the current script version, `--no-compile` generates and validates the JSON and LaTeX without running XeLaTeX:

```bash
poetry run python generate_resume.py \
  --history master/detailed_history.md \
  --schema schemas/resume_schema.json \
  --template templates/resume.tex \
  --job job_descriptions/example_role.md \
  --output-dir output \
  --no-compile
```

Run `poetry run python generate_resume.py --help` to see the options available in your checked-out version.

## Customization

- **Career history:** Add detail and context to improve the model's ability to select relevant accomplishments.
- **Role order:** Change the `Role Order` list to control employment ordering. Keep the IDs synchronized with the work-history sections.
- **Job description:** Use a separate file for each application.
- **LaTeX template:** Edit `templates/resume.tex` to change layout and typography.
- **JSON Schema:** Change `schemas/resume_schema.json` only when the output data structure itself needs to change.
- **Model:** Set `OPENAI_MODEL` to a model available to your API account.

## Important considerations

- **Factual accuracy:** Review every generated statement. The model can rephrase source material, but should not create unsupported claims.
- **One-page constraint:** The renderer validates the PDF length. If content does not fit, improve selection and wording before reducing readability.
- **Privacy:** Your career history contains personal information. Keep it private, do not commit it, and protect your API key.
- **API usage and cost:** API calls are billed separately from a ChatGPT subscription. Review current API pricing and usage limits before generating resumes.
- **Human review:** Generated resumes are drafts. Verify names, dates, claims, source references, and final PDF layout before submitting.

## License

See [LICENSE](LICENSE) for license terms.
