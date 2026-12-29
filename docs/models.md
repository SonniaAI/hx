# Models and sign-in

The **working model** executes your request. An optional **reviewer** checks changes and jobs. A short edit fully specified by your request can skip that step. Use `/review` to request it. On first launch, choose the working model and then the reviewer, or select **No reviewer**. HX displays sign-in instructions alongside each option. Esc cancels without saving. Your choices are stored locally. In a conversation, `/model` changes the working model and `/reviewer` changes or disables the reviewer. `hx setup` does the same non-interactively and lists what is available.

HX runs models either in its built-in engine, which calls the provider's API, or through the vendor's own command-line program:

| Access | Sign-in | Working model | Reviewer |
|---|---|---|---|
| ChatGPT plan, built in | `hx login chatgpt` | GPT-6.2, low | GPT-6.3 Astra, medium |
| Claude plan, through Claude Code | `claude auth login` | Claude Sonnet 5.5, medium | Claude Opus 5.6, medium |
| Google account, through Antigravity | `agy login` | Gemini Helium, medium | Gemini 4 Neon, high |
| Meta account, through Muse Code | `muse login` | Muse Ember 1.1, max | |
| OpenAI API key, built in | `hx login openai` or `OPENAI_API_KEY` | GPT-6.2, low | GPT-6.3 Astra, medium |
| Anthropic API key, built in | `hx login anthropic` or `ANTHROPIC_API_KEY` | Claude Sonnet 5.5, medium | Claude Opus 5.6, medium |
| Meta API key, built in | `META_API_KEY` | Muse Ember 1.1, max | |

The working model and reviewer can come from different providers. For example, GPT-6.3 Astra can review a change made by a model from another provider. The settings above are available combinations, not benchmark results.

The [Coding Agent Index estimate](https://hx.sonnia.ai/#number) describes the research runtime, not a measurement of this client. The cost projection uses **Muse Ember 1.1** (max) as the baseline and includes **Claude Opus 5.6** (medium) review. The question comparison used Ember alone as the working model. The change proxy averages results from Ember and **GPT-6.1 Terra** (high) where both ran; 73 of the 113 changes have only Terra results. No performance gain is credited for terminal tasks pending a stronger control.

Your choice of models affects both quality and cost. With a subscription, usage counts against your plan’s allowance.

```bash
hx setup --small chatgpt --reviewer claude
hx setup --small muse --reviewer none
hx setup --small claude/claude-haiku-5-5:low
```

## Other providers and local models

The built-in engine supports every endpoint that implements the OpenAI or the Anthropic API, including a model server on your own machine:

```bash
hx setup --small my-model --small-provider openai-chat --small-base http://localhost:8000/v1
hx setup --small openai/gpt-oss-120b:high --small-provider openai-chat --small-base https://openrouter.ai/api/v1 --small-key-env OPENROUTER_API_KEY
```

The configuration is stored in `~/.hx/setup.json`. HX ignores model settings inside a project, so a cloned repository cannot redirect your code or your key to another endpoint.

## Plans and permissions

- **ChatGPT.** The built-in engine uses OpenAI's sign-in for local programs. Usage counts against your plan: [usage settings](https://chatgpt.com/settings/usage). It works with every HX plan, including the free one. [More about ChatGPT plans](https://help.openai.com).
- **Claude.** With a Claude plan, HX starts your installation of Claude Code, which uses its own sign-in. HX has no access to those credentials and does not modify the program. With an API key, Claude runs in the built-in engine.
- **Antigravity and Muse Code.** HX starts the program non-interactively with a task. Antigravity runs with its permission prompts disabled, Muse Code in its own sandbox. HX cannot intercept their individual commands and checks the changed files afterwards. For Antigravity, [hooks](hooks.md) add the check before each command.

## Differences between the engines

The interface is the same for every working model, but the programs report different amounts of detail:

| Working model in | Text | Commands | Rules that ask |
|---|---|---|---|
| built-in engine | streamed | with output | open a prompt |
| Claude Code | per completed message | with output | open a prompt |
| Muse Code, Antigravity | per completed message | as far as the program reports them, without exit status | cannot ask before a command |

With the built-in engine, a message that you type during a request is read before the next step. With the other programs it is read after the current reply.

HX reports the cost of each request at list prices, even when a plan covers it.
