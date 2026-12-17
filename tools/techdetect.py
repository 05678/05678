"""Detect the technologies a repository uses from its file list and manifests.

Only technology names leave this module, never paths or repository names.
"""
from __future__ import annotations

import fnmatch
import re
from typing import Callable

CATEGORIES = ("Platforms & frameworks", "Data & messaging", "Build & tooling", "Infrastructure & CI")
FRAMEWORKS, DATA, BUILD, INFRA = CATEGORIES

# Files whose presence alone names a technology (glob on the path, case-insensitive).
FILE_RULES: list[tuple[str, str, str]] = [
    ("**/dockerfile", "Docker", INFRA), ("dockerfile", "Docker", INFRA),
    ("**/*.dockerfile", "Docker", INFRA),
    ("**/docker-compose*.y*ml", "Docker Compose", INFRA), ("docker-compose*.y*ml", "Docker Compose", INFRA),
    ("**/compose.y*ml", "Docker Compose", INFRA), ("compose.y*ml", "Docker Compose", INFRA),
    (".github/workflows/*.y*ml", "GitHub Actions", INFRA),
    ("ansible.cfg", "Ansible", INFRA), ("**/roles/*/tasks/*.y*ml", "Ansible", INFRA),
    ("**/*.tf", "Terraform", INFRA), ("*.tf", "Terraform", INFRA),
    ("**/nginx*.conf", "Nginx", INFRA), ("nginx*.conf", "Nginx", INFRA),
    ("**/caddyfile", "Caddy", INFRA), ("caddyfile", "Caddy", INFRA),
    ("**/*.service", "systemd", INFRA), ("*.service", "systemd", INFRA),
    ("**/*.nft", "nftables", INFRA), ("*.nft", "nftables", INFRA),
    ("build.gradle*", "Gradle", BUILD), ("settings.gradle*", "Gradle", BUILD), ("**/build.gradle*", "Gradle", BUILD),
    ("pom.xml", "Maven", BUILD), ("**/pom.xml", "Maven", BUILD),
    ("package.json", "Node.js", FRAMEWORKS), ("**/package.json", "Node.js", FRAMEWORKS),
    ("pnpm-lock.yaml", "pnpm", BUILD), ("**/pnpm-lock.yaml", "pnpm", BUILD),
    ("bun.lock*", "Bun", BUILD), ("**/bun.lock*", "Bun", BUILD),
    ("composer.json", "Composer", BUILD), ("**/composer.json", "Composer", BUILD),
    ("cargo.toml", "Cargo", BUILD), ("**/cargo.toml", "Cargo", BUILD),
    ("pyproject.toml", "pip / pyproject", BUILD), ("requirements*.txt", "pip / pyproject", BUILD),
    ("**/*.sql", "SQL", DATA), ("*.sql", "SQL", DATA),
    ("**/plugin.yml", "Bukkit plugin API", FRAMEWORKS), ("**/paper-plugin.yml", "Paper", FRAMEWORKS),
    ("**/velocity-plugin.json", "Velocity", FRAMEWORKS),
]

# Manifests read for dependencies: path glob -> [(regex on the text, technology, category)].
MANIFEST_RULES: dict[str, list[tuple[str, str, str]]] = {
    "package.json": [
        (r'"react"\s*:', "React", FRAMEWORKS), (r'"next"\s*:', "Next.js", FRAMEWORKS),
        (r'"vue"\s*:', "Vue", FRAMEWORKS), (r'"svelte"\s*:', "Svelte", FRAMEWORKS),
        (r'"@sveltejs/kit"\s*:', "SvelteKit", FRAMEWORKS), (r'"astro"\s*:', "Astro", FRAMEWORKS),
        (r'"vite"\s*:', "Vite", BUILD), (r'"express"\s*:', "Express", FRAMEWORKS),
        (r'"fastify"\s*:', "Fastify", FRAMEWORKS), (r'"hono"\s*:', "Hono", FRAMEWORKS),
        (r'"@nestjs/core"\s*:', "NestJS", FRAMEWORKS), (r'"electron"\s*:', "Electron", FRAMEWORKS),
        (r'"discord\.js"\s*:', "discord.js", FRAMEWORKS), (r'"tailwindcss"\s*:', "Tailwind CSS", FRAMEWORKS),
        (r'"socket\.io"\s*:', "Socket.IO", DATA), (r'"prisma"\s*:|"@prisma/client"\s*:', "Prisma", DATA),
        (r'"drizzle-orm"\s*:', "Drizzle", DATA), (r'"(ioredis|redis)"\s*:', "Redis", DATA),
        (r'"(pg|postgres)"\s*:', "PostgreSQL", DATA), (r'"(mysql2?|mariadb)"\s*:', "MySQL / MariaDB", DATA),
        (r'"(mongodb|mongoose)"\s*:', "MongoDB", DATA), (r'"better-sqlite3"\s*:', "SQLite", DATA),
        (r'"vitest"\s*:', "Vitest", BUILD), (r'"jest"\s*:', "Jest", BUILD),
        (r'"@playwright/test"\s*:|"playwright"\s*:', "Playwright", BUILD),
        (r'"eslint"\s*:', "ESLint", BUILD), (r'"typescript"\s*:', "TypeScript compiler", BUILD),
    ],
    "build.gradle*": [
        (r"io\.papermc|paper-api|paperweight", "Paper", FRAMEWORKS), (r"folia-api", "Folia", FRAMEWORKS),
        (r"velocity-api|com\.velocitypowered", "Velocity", FRAMEWORKS), (r"spigot-api", "Spigot", FRAMEWORKS),
        (r"org\.springframework", "Spring", FRAMEWORKS), (r"io\.ktor", "Ktor", FRAMEWORKS),
        (r"net\.dv8tion|\bJDA\b", "JDA", FRAMEWORKS), (r"net\.kyori|adventure-api", "Adventure", FRAMEWORKS),
        (r"lettuce|jedis|redisson", "Redis", DATA), (r"postgresql", "PostgreSQL", DATA),
        (r"mysql|mariadb", "MySQL / MariaDB", DATA), (r"HikariCP|hikaricp", "HikariCP", DATA),
        (r"junit", "JUnit", BUILD), (r"com\.gradleup\.shadow|johnrengelman\.shadow", "Shadow", BUILD),
    ],
    "pom.xml": [
        (r"io\.papermc|paper-api", "Paper", FRAMEWORKS), (r"spigot-api", "Spigot", FRAMEWORKS),
        (r"velocity-api", "Velocity", FRAMEWORKS), (r"org\.springframework", "Spring", FRAMEWORKS),
        (r"postgresql", "PostgreSQL", DATA), (r"mysql|mariadb", "MySQL / MariaDB", DATA),
        (r"junit", "JUnit", BUILD),
    ],
    "composer.json": [
        (r'"laravel/framework"', "Laravel", FRAMEWORKS), (r'"livewire/livewire"', "Livewire", FRAMEWORKS),
        (r'"filament/filament"', "Filament", FRAMEWORKS), (r'"symfony/', "Symfony", FRAMEWORKS),
        (r'"phpunit/phpunit"', "PHPUnit", BUILD), (r'"pestphp/pest"', "Pest", BUILD),
    ],
    "requirements*.txt": [
        (r"(?im)^django\b", "Django", FRAMEWORKS), (r"(?im)^flask\b", "Flask", FRAMEWORKS),
        (r"(?im)^fastapi\b", "FastAPI", FRAMEWORKS), (r"(?im)^aiohttp\b", "aiohttp", FRAMEWORKS),
        (r"(?im)^discord\.py\b", "discord.py", FRAMEWORKS), (r"(?im)^ansible(-core)?\b", "Ansible", INFRA),
        (r"(?im)^sqlalchemy\b", "SQLAlchemy", DATA), (r"(?im)^pytest\b", "pytest", BUILD),
    ],
    "pyproject.toml": [
        (r"\bdjango\b", "Django", FRAMEWORKS), (r"\bflask\b", "Flask", FRAMEWORKS),
        (r"\bfastapi\b", "FastAPI", FRAMEWORKS), (r"\baiohttp\b", "aiohttp", FRAMEWORKS),
        (r"\bsqlalchemy\b", "SQLAlchemy", DATA), (r"\bpytest\b", "pytest", BUILD),
    ],
    "cargo.toml": [
        (r"(?m)^tokio\b", "Tokio", FRAMEWORKS), (r"(?m)^axum\b", "Axum", FRAMEWORKS),
        (r"(?m)^actix-web\b", "Actix Web", FRAMEWORKS), (r"(?m)^sqlx\b", "SQLx", DATA),
        (r"(?m)^serde\b", "Serde", FRAMEWORKS),
    ],
}
MAX_MANIFESTS = 12   # manifests read per repository: bounds the API calls


def _match(path: str, pattern: str) -> bool:
    return fnmatch.fnmatch(path.lower(), pattern)


def manifests(paths: list[str]) -> list[tuple[str, str]]:
    """(path, manifest kind) for the manifests worth reading, shallowest first, bounded."""
    found = []
    for path in sorted(paths, key=lambda p: (p.count("/"), p)):
        if "node_modules/" in path or "/vendor/" in path or path.startswith("vendor/"):
            continue
        name = path.rsplit("/", 1)[-1]
        for kind in MANIFEST_RULES:
            if fnmatch.fnmatch(name.lower(), kind):
                found.append((path, kind))
                break
        if len(found) >= MAX_MANIFESTS:
            break
    return found


def detect(paths: list[str], read: Callable[[str], str | None]) -> dict[str, str]:
    """Technology -> category for one repository."""
    techs: dict[str, str] = {}
    for path in paths:
        for pattern, tech, cat in FILE_RULES:
            if _match(path, pattern):
                techs.setdefault(tech, cat)
    for path, kind in manifests(paths):
        text = read(path)
        if not text:
            continue
        for regex, tech, cat in MANIFEST_RULES[kind]:
            if re.search(regex, text):
                techs.setdefault(tech, cat)
    return techs
