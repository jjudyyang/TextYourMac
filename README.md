# TextYourMac: Text-first Mac Automation

Control your Mac with AI agents through text-first workflows.

## Current Functionality

1. **Text your Mac**: Send iMessage commands and route them through the backend.
2. **Desktop Operator bridge**: Forward prompts to Agent-S/Desktop Operator and stream action updates to the UI.
3. **Notion organization**: Create pages directly or run fuzzy Notion MCP create/update tasks.
4. **Calendar commands**: Query and create Google Calendar events with confirmation.
5. **Image context**: Understand image attachments through OpenAI multimodal calls.

## Overview

The project is organized into three folders:

1. `Agent-S` - Desktop Operator, a fork of the Agent-S computer-use framework.
2. `backend` - Flask server for iMessage, task routing, Notion, and Calendar.
3. `frontend` - Electron UI for prompts, current actions, and screenshots.

## Quick Start

All you need is a single LLM key. Export `OPENAI_API_KEY` or the key for your preferred provider.

**1. Install dependencies**

```bash
git clone https://github.com/jjudyyang/TextYourMac.git
cd TextYourMac

cd Agent-S
uv sync

cd ../backend
uv sync

cd ../frontend
SHARP_IGNORE_GLOBAL_LIBVIPS=1 npm install --ignore-scripts
npm rebuild sharp
```

**2. Provide API keys**

```bash
export OPENAI_API_KEY="sk-your-openai-key"

```

Use `backend/.env.example` as the backend environment checklist.

**3. Give Agent Permission to Control Keyboard/Mouse**

When you launch for the first time, macOS may ask for Accessibility, Automation, and Disk Access permissions for Terminal or VS Code.

**4. Launch TextYourMac**

In the base directory:

```bash
./run.sh
```

The UI Grounding endpoint is no longer live. This is only needed for the highest-accuracy click targeting.

## Why TextYourMac?

TextYourMac lets you message your computer directly through iMessage while keeping the automation backend local and hackable.
