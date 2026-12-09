"""Deterministic keyword categorization.

Used whenever Ollama is unavailable so every stored article still has a
category the frontend can filter on. AI categorization overrides it.
"""

import re

from app.features.news.constants import NewsCategory

# Checked in order: more specific categories first.
_RULES: list[tuple[NewsCategory, tuple[str, ...]]] = [
    (
        NewsCategory.MACHINE_LEARNING,
        ("machine learning", "machinelearning", "deep learning", "neural network",
         "pytorch", "tensorflow", "scikit", "training data", "fine-tuning", "fine tuning"),
    ),
    (
        NewsCategory.AI,
        ("ai", "llm", "llms", "gpt", "openai", "anthropic", "claude", "gemini", "ollama",
         "chatbot", "rag", "agent", "agents", "artificial intelligence", "genai"),
    ),
    (
        NewsCategory.DATABASE,
        ("database", "postgres", "postgresql", "mysql", "sqlite", "mongodb", "redis",
         "sql", "nosql", "neon", "supabase", "orm"),
    ),
    (
        NewsCategory.DEVOPS,
        ("devops", "kubernetes", "k8s", "docker", "ci/cd", "terraform", "ansible",
         "github actions", "observability", "helm", "sre"),
    ),
    (
        NewsCategory.CLOUD,
        ("cloud", "aws", "azure", "gcp", "google cloud", "serverless", "lambda",
         "cloudflare", "vercel", "s3"),
    ),
    (
        NewsCategory.FRONTEND,
        ("frontend", "front-end", "react", "nextjs", "next.js", "vue", "svelte", "angular",
         "css", "html", "tailwind", "javascript", "typescript", "browser", "ui", "ux"),
    ),
    (
        NewsCategory.BACKEND,
        ("backend", "back-end", "api", "fastapi", "django", "flask", "python", "node",
         "nodejs", "node.js", "golang", "rust", "java", "spring", "microservices", "graphql"),
    ),
]

_PATTERNS = [
    (category, re.compile(r"(?<!\w)(" + "|".join(re.escape(k) for k in keywords) + r")(?!\w)"))
    for category, keywords in _RULES
]


def categorize(title: str, description: str | None = None, tags: list[str] | None = None) -> NewsCategory:
    text = f"{title} {description or ''} {' '.join(tags or [])}".lower()

    # Title matches win over description matches.
    for scope in (title.lower(), text):
        for category, pattern in _PATTERNS:
            if pattern.search(scope):
                return category

    return NewsCategory.GENERAL
