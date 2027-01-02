# Models and sign-in

Start `hx` in your project. Choose the **working model** that will answer questions and edit files. Then choose a **reviewer** to check changes and jobs, or **No reviewer**. You can mix providers. HX remembers your choices on this machine.

- `/model` changes the working model. `/reviewer` changes or disables the reviewer.
- `/review` requests a review, for example after a small edit that skipped automatic review or when the reviewer did not answer.
- `/status` shows your selections and the estimated cost of requests in this conversation. `/usage` shows more detail. These are list prices, not a bill. If you use a subscription, requests count against its limits.

The conversation estimate includes the working model, the reviewer and steps such as classifying your request. If you interrupt a job and continue it, HX keeps the usage already reported. `/resume` shows the estimate for each conversation. **Partial** means HX could price only part of the work. **Cost unavailable** means HX has no usable price. A provider may not report usage before a disconnection. Older conversations may be missing charges, and separate activities such as creating rules and running trials are not included.

## How strong the reviewer has to be

The reviewer checks changes and jobs. It also answers questions that need only knowledge. A small model is not enough for this part. Your working model can be as small as you like.

- **Minimum:** GPT-6.2 Sol (medium). HX refuses a reviewer that it knows to be weaker.
- **Recommended:** GPT-6.3 Astra (medium) or stronger. Every reviewer in the HX menu is at this level.

If you name a model yourself, this is the effort level it needs:

| Reviewer | Meets the minimum from | Recommended from |
|---|---|---|
| Claude Fable 5.2 | low | high |
| Claude Opus 5.6 | low | low |
| Claude Sonnet 5.5 | max | |
| Claude Sonnet 5.6 | medium | high |
| Gemini 4 Carbon | low | high |
| Gemini 4 Neon | medium | high |
| Gemini Helium | high | xhigh |
| GPT-6.2 Sol | medium | max |
| GPT-6.3 Astra | medium | medium |

We set these levels by the [Artificial Analysis](https://artificialanalysis.ai) Index of 30 December 2026. HX accepts a model that it does not know, for example a local one, and reminds you of the minimum.

## Give a kind of request its own model

HX recognizes four kinds of requests: questions about the project, changes, single operations and jobs with a result that can be checked. All of them go to your working model unless you assign another one:

```sh
hx models                                          # show which model does what
hx models change claude/claude-opus-5-6:low        # changes go to this model
hx models change none                              # changes go to the working model again
```

In a conversation, `/models` does the same. Write a model as `ENGINE/MODEL:EFFORT`, as in `hx setup`. If you assign the model that is also your reviewer, HX skips the review, because a model should not approve its own work.

**Questions that need nothing from the project** go to the reviewer. It gives one reply without opening files, with little effort but never below the minimum. HX marks a reply that the model is unsure about. If the question does need the project, or the reviewer does not answer, your working model takes over. Without a reviewer, the working model answers all questions.

## Switching models

You can change models at any time. Your rules stay as they are, but not all of them carry over equally well:

- **Rules that check the result** work with any model. The tests have to pass after an edit, whoever made it.
- **Advice on how to work** depends on the model, because each has its own habits. One hedges and cuts too much, another leaves in text that doesn't belong. Advice that corrects one of them can mislead another.

So HX doesn't rely on advice alone. It checks the finished work and sends back only the problems it finds, so each model corrects its own mistakes.

If you have written instructions for one model, for example in `AGENTS.md`, read them again after a switch. To see whether HX helps the new model, [run a trial](trial.md): it repeats past changes from your own project with and without HX.

## Sign in to your provider

Use the command for your account. Signing in to Sonnia with `hx login` is separate and not required to use the free agent.

| Access | Sign-in | Working model | Reviewer |
|---|---|---|---|
| ChatGPT plan, built in | `hx login chatgpt` | GPT-6.2 Sol, low | GPT-6.3 Astra, medium |
| Claude plan, through Claude Code | `claude auth login` | Claude Sonnet 5.5, medium | Claude Opus 5.6, medium |
| Google account, through Antigravity | `agy login` | Gemini Helium, medium | Gemini 4 Neon, high |
| Meta account, through Muse Code | `muse login` | Muse Ember 1.1, max | |
| OpenAI API key, built in | `hx login openai` or `OPENAI_API_KEY` | GPT-6.2 Sol, low | GPT-6.3 Astra, medium |
| Anthropic API key, built in | `hx login anthropic` or `ANTHROPIC_API_KEY` | Claude Sonnet 5.5, medium | Claude Opus 5.6, medium |
| Meta API key, built in | `META_API_KEY` | Muse Ember 1.1, max | |

## When a model is not available

If your plan's limit is used up, you are not signed in, the provider has closed an account or its safety check turns a request down, HX asks once, shows the provider's reason and stops asking. If a service is only busy, HX tries again for up to six minutes.

Without its review, a change or a job stays in your folder and HX tells you that the review is missing. When the reviewer is available again, `/review` or `hx -p --resume` asks for it.

## What the agent can check

- **Built-in models and Claude Code:** HX can show command output and ask before an action. Claude subscriptions use your local Claude Code sign-in. API keys use HX directly.
- **Antigravity and Muse Code:** HX checks changed files afterwards but cannot always check a command before it runs. Antigravity runs without its usual approval prompts. Use [hooks](hooks.md) for command checks in Antigravity. Muse Code uses its own sandbox.

## Set up a model from the shell

Run `hx setup` to see the available options. For example, to use a ChatGPT plan without a reviewer:

```sh
hx setup --small chatgpt --reviewer none
```

For a local model with an OpenAI-compatible endpoint, substitute your model name and server address:

```sh
hx setup --small my-model --small-provider openai-chat --small-base http://localhost:8000/v1
```

Use `hx setup --help` for other providers. HX stores your choices in `~/.hx/setup.json` and ignores model settings in the project.

## Models in the research estimate

The [Coding Agent Index estimate](https://hx.sonnia.ai/#number) comes from our own evaluations. **Muse Ember 1.1** (max), **GPT-6.1 Terra** (high) and **GPT-6.2 Sol** (low) did the work, and **Claude Opus 5.6** (medium) reviewed changes. For questions about a codebase it includes the released client with GPT-6.2 Sol (low). For changes it still rests on our research runtime, and it counts no gain on terminal tasks. With other models, expect other results and costs.
