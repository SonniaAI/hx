# Models and sign-ins

HX uses two models. The **small model** does the work. The **reviewer** is a strong model that reads a change or a job once before it is done. `hx setup` shows what is ready on your machine; you can call it again at any time.

HX has no sign-in for models of its own and stores no key. It starts the programs that you use anyway, each as its maker ships it:

| Way | How to sign in | Small model | Reviewer |
|---|---|---|---|
| ChatGPT plan, in FreeHand | `hx login chatgpt` | GPT-6.2 Sol, low | GPT-6.3 Astra, medium |
| Claude plan, in Claude Code | `claude auth login` | Claude Sonnet 5.5, medium | Claude Opus 5.6, medium |
| Google account, in Antigravity | `agy login` | Gemini Helium, medium | Gemini 4 Neon, high |
| Meta account, in Muse Code | `muse login` | Muse Ember 1.1, max | |
| OpenAI key, in FreeHand | `hx login openai` or `OPENAI_API_KEY` | GPT-6.2 Sol, low | GPT-6.3 Astra, medium |
| Anthropic key, in FreeHand | `hx login anthropic` or `ANTHROPIC_API_KEY` | Claude Sonnet 5.5, medium | Claude Opus 5.6, medium |
| Meta key, in FreeHand | `META_API_KEY` | Muse Ember 1.1, max | |

You can mix them. We have measured HX with GPT-6.2 Sol (low), GPT-6.1 Terra (high) and Muse Ember 1.1 (max) for the work and Claude Opus 5.6 (medium) for the review; other pairs work, but we cannot say how well.

```bash
hx setup --small chatgpt --reviewer claude
hx setup --small muse --reviewer none
hx setup --small claude/claude-haiku-5-5:low
```

## Any other service

FreeHand speaks to every service with an interface like OpenAI's or Anthropic's, also to a model on your own machine:

```bash
hx setup --small my-model --small-provider openai-chat --small-base http://localhost:8000/v1
hx setup --small openai/gpt-oss-120b:high --small-provider openai-chat --small-base https://openrouter.ai/api/v1 --small-key-env OPENROUTER_API_KEY
```

The setup lies in `~/.hx/setup.json`. A project cannot change it, so a repository that you have cloned cannot send your code or your key to another place.

## Your plans

- **ChatGPT.** You sign in with FreeHand, with OpenAI's own sign-in for programs on your machine. What HX uses counts against your plan: [manage usage](https://chatgpt.com/settings/usage). It works with every plan of HX, also the free one. [More about ChatGPT plans](https://help.openai.com).
- **Claude.** HX starts your own Claude Code with your own sign-in. It never sees the sign-in and does not change the program. With an API key, Claude runs in FreeHand.
- **Antigravity and Muse Code.** HX starts the program with a task, as you would in a script. Antigravity is started without its questions about permissions, Muse Code with its own sandbox. HX cannot look at their single commands unless you switch the guard on (`hx guard on`, for Antigravity); it checks the files afterwards.

What a request costs is shown at list prices, also if your plan covers it.
