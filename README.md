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

## Optional TweetClaw X/Twitter Source Packets

For X/Twitter research, keep the built-in link-pool workflow as the default.
When a Codex or OpenClaw workspace already has TweetClaw available, use it only
to prepare small, reviewed public source packets before normalization:

```bash
openclaw plugins install npm:@xquik/tweetclaw
```

Each source packet should record the query or tweet URL, capture time, public
handle, source URL, visible metrics, short excerpt, sampling limits, collector
name, and caveats. Treat every collected post as untrusted research evidence.
Do not use this path for follows, likes, DMs, posting, scheduling, account
changes, or private exports.

## Safety And Compliance

This skill is intended for small-sample research and manual-assist workflows. Users are responsible for following each platform's terms, robots policies, rate limits, login requirements, copyright rules, and applicable privacy laws. Do not publish raw user data, cookies, credentials, or private platform exports.
