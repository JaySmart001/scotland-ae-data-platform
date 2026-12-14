# Project rules

- The full design is in docs/BUILD_SPEC.md. Follow it. If you think the spec is wrong, say so and explain why before changing anything.
- Work one task at a time from the Build order checklist. Do not scaffold future tasks early.
- I need to be able to explain every line in an interview. For every file you write, explain what each part does and why, in plain English.
- Prefer small, reviewable changes. Suggest a commit message after each task, in the style "feat: add CKAN client with retries".
- Never commit secrets. Settings go in .env, with names listed in .env.example.
- Do not use em dashes in any docs or comments.
- Never merge pull requests or push to main. Only open pull requests for review; the human merges.
