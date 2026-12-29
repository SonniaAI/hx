# Privacy

On first launch HX asks: **Allow Sonnia AI to use your requests and responses to improve HX?**

**Allow** is selected by default. Press Enter to confirm, choose **Don't allow** to decline, or press Esc to decide next time. HX works either way. Until you confirm, HX sends Sonnia neither requests nor automatic account summaries.

For `hx -p` in a terminal, press Enter or type `y` to allow, `n` to decline or `s` to skip. Without a terminal, HX never makes the choice for you.

## Change your choice

Type `/privacy` in HX to see or change the setting. From a shell, use:

| What you want to do | Command |
|---|---|
| Check the current setting | `hx privacy` |
| Stop sharing on this machine | `hx privacy off` |
| Exclude this folder and its subfolders | `hx privacy off --project` |
| Share new requests on this machine | `hx privacy on` |
| Remove an exclusion from the current folder | `hx privacy on --project` |
| See the last request record sent | `hx privacy last` |
| Delete all request records sent by this installation | `hx privacy delete` |

Turning sharing off discards pending records for that scope. Turning it back on does not upload older requests. Deleting records does not turn sharing off. To do both, run `hx privacy off` and then `hx privacy delete` on each machine.

## If you allow sharing

After a request, HX sends Sonnia a record called a trace. It includes your request, the reply, commands, code changes, review feedback and the outcome. HX may update that record if you rate or undo the work. If you connect an account, HX also sends a summary for your activity overview.

HX tries to mask secrets before sending anything. It can miss sensitive text, including code quoted in a reply. **Keep sharing off for projects you cannot share.** We use these records to improve HX and keep traces for up to 24 months unless you delete them sooner. See the [privacy policy](https://hx.sonnia.ai/privacy/) for storage, access and your rights.

## Other connections

- **Your models.** The providers you choose receive the requests and code they need to answer. Turning off sharing with Sonnia does not change that.
- **Rules and tools.** Sonnia receives rules you submit for checking or saving. `hx learn` sends a summary of project changes with file names replaced by numbers. The gateway sends tool and argument names and types, not the values you pass to tools.
- **Trials and automation.** HX sends no traces from `hx trial`, other agents using hooks or the gateway, or runs with `CI=1`, `HX_SHARE=0` or `DO_NOT_TRACK=1`. A trial may contact your repository host to check whether the project is public. Enterprise trace sharing is off by default.
