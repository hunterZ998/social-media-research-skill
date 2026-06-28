# Social Media Research Skill

A Codex skill for collecting and normalizing small research samples from social media and review surfaces, then applying lightweight UX coding for product, topic, and competitor research.

## What It Supports

- Platform-oriented collection workflows for YouTube, Reddit, X/Twitter, Bilibili, Zhihu, Xiaohongshu, and WeChat.
- Supplemental research helpers for Google Search, technology media, and Product Hunt.
- Config-driven research topics and platform settings.
- Normalized JSON/CSV/Markdown outputs.
- Lightweight UX theme, sentiment, confidence, and evidence extraction.

## Repository Layout

```text
social-media-research-skill/
├── social-media-research/
│   ├── SKILL.md
│   ├── agents/openai.yaml
│   ├── scripts/
│   └── references/
├── README.md
├── LICENSE
└── .gitignore
```

The installable skill folder is `social-media-research/`.

## Install From GitHub

Use Codex's skill installer with this repository and skill path:

```bash
install-skill-from-github.py --repo hunterZ998/social-media-research-skill --path social-media-research
```

Restart Codex after installation so the new skill is discovered.

## Basic Use

Copy the sample config and replace placeholders:

```bash
cp social-media-research/scripts/config/sample_research_config.json social-media-research/scripts/config/research_config.json
```

Run from the scripts directory:

```bash
cd social-media-research/scripts
python run.py status
python run.py smoke --platform youtube --max-detail 3 --label pilot
python run.py collect --platform reddit --max-samples 5 --label pilot
python run.py normalize --run-dir runs/<run_id>
```

## Safety And Compliance

This skill is intended for small-sample research and manual-assist workflows. Users are responsible for following each platform's terms, robots policies, rate limits, login requirements, copyright rules, and applicable privacy laws. Do not publish raw user data, cookies, credentials, or private platform exports.
