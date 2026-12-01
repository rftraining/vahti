# Vahti - project context for AI assistants

## What this is
Vahti ("watchman" in Finnish) is a course project for the Linux Server course at
Haaga-Helia UAS. A team of local AI agents (Ollama, model `qwen2.5:3b`, CPU only)
inspects an Ubuntu Server VM every morning and pushes a report through ntfy.
Repository: https://github.com/rftraining/vahti

## Architecture (see README.md)
- `vahti/tools.py` - 8 read-only tools, fixed argv, no shell. Since v1.1 every
  tool returns its own verdict (OK / WARNING / CRITICAL). `checks_summary()`
  turns the tool results into one line per check, worst first, without AI;
  since v1.3 reports and notifications start with it (see `run_once`).
- `vahti/agents.py` - tool-calling loop with fallbacks for small models.
- `vahti/orchestrator.py` - `single` mode (1 agent, 8 tools) and `multi` mode
  (system agent + security agent + writer). Final report is JSON constrained by
  a schema, rendered to Markdown in Python.
- `vahti/llm.py` - Ollama client. `speed()` sends a short fixed prompt without
  tools and returns tokens per second (`eval_count` / `eval_duration`, which is
  in nanoseconds). `num_thread` ([llm], 0 = Ollama decides) is sent only if > 0.
- `vahti/__main__.py` - CLI: `run`, `tools`, `check`, `speed`, `bench`, `stats`.
- `install.sh` - installs Ollama, user `vahti`, sudoers whitelist, systemd timer.
  Model choice: RAM first, then measured speed. Below `MIN_TOKENS_PER_S`
  (default 5) or on a failed test it falls back to `qwen2.5:1.5b`, but only if
  it chose the model itself (not with `MODEL=...`, not with an existing config,
  where it only warns). A new config gets `num_thread` = cores - 1 (minimum 1).
  It warns if `dmesg` contains "soft lockup".
- Python standard library only. No pip dependencies. Keep it that way.

## Rules
- The agent must stay read-only. Never add a tool that takes a free-form
  command or path from the model.
- The only root command is `/usr/sbin/ufw status` (see `sudoers/vahti`).
- `NoNewPrivileges` is deliberately not set in the service (it would block sudo).
- Code, comments and README are in English. The student speaks French.
- Do not invent test results. Results come from the student's VM only.

## Test environment
- VirtualBox VM on Windows, Ubuntu Server, 4 vCPU, about 8 GB RAM, 12 GB disk.
- Network: NAT with port forwarding host 2222 -> guest 22.
- Installed paths: /opt/vahti (code), /etc/vahti/vahti.conf, /var/lib/vahti
  (reports, metrics.jsonl).

## History so far (material for the report's "problems" section)
1. `git clone` asked for a password: the repository was private.
2. Cloning with `sudo` caused "dubious ownership" and permission errors.
3. GitHub web upload flattened the folders; installer failed half-way.
4. That failure left an empty config file, which the next install "kept".
5. Installer did not write the ntfy topic: trailing space missing in the
   example config, so the sed pattern did not match. Fixed in install.sh.
6. VM had 9 vCPUs: kernel "soft lockup" messages, model hung. Fixed with 4.
7. VM was bridged with a public IP address and no firewall. Switched to NAT.
8. SSH test scenario "succeeded" without an SSH server running, so it tested
   nothing. The script now checks for port 22 first.
9. v1.0 results: tools 8/8 called, but 0 % of reports followed the format, a
   disk at 70 % was called critical, and one report said STATUS OK during
   three injected incidents. Multi-agent mode detected fewer incidents than
   single mode.
10. Run times varied from 65 s to 1338 s for the same task (host power state).

11. The model was chosen from the RAM only, which says nothing about speed
    (see 6 and 10). The installer now measures tokens per second and limits
    the threads (version 1.2.0). Not yet tested on the VM: the speed-based
    fallback and the `speed` command against a real Ollama.
12. The severity labels written by the model are not reliable (real example:
    `[CRITICAL] No failed systemd units.`). Since version 1.3.0 every report
    and notification starts with a "Checks" list computed by the code; the
    notification title and priority follow the checks, not the AI. The AI
    text is kept below, unchanged, and is still graded in the metrics
    (`status`, `status_expected`, `status_correct` keep their meaning).
    Unit tests pass on the Windows host in a Python 3.10 container (there is
    no Python on Windows itself); not yet run on the VM.
13. A check with the verdict UNKNOWN (tool unavailable) did not raise the
    overall status: five of eight tools could fail and the title still said
    "Checks: OK". Since version 1.3.1 an UNKNOWN check (or a result without a
    verdict line) makes the overall status at least WARNING, UNKNOWN lines
    are listed with the warnings, and the agents are told to report such a
    check as WARNING. `facts_status` returns UNKNOWN only for no results.

## Still to do
- On the VM: `python3 -m unittest discover -s tests -v`, then
  `sudo ./install.sh` and `sudo -u vahti vahti speed`; note the tokens/s.
- Benchmark (`vahti bench --runs 2 --expect intruder --expect
  vahti-test-fail --expect threshold`) and compare with v1.0 in `vahti stats`.
  Runs made from now on are recorded as 1.3.1 (1.2 added `num_thread` and the
  speed test, 1.3 the "Checks" list, 1.3.1 UNKNOWN counted as WARNING, which
  also changes `status_expected`; the AI report format is that of 1.1).
- Run `tests/scenarios/cleanup.sh`, enable UFW, show that the status changes.
- Check the timer: `systemctl list-timers vahti.timer`.
- Write the 2-5 page report in the Haaga-Helia template, and a video script.
