# Vahti

*Vahti* is Finnish for "watchman". It is a small team of AI agents that inspects
an Ubuntu server every morning and sends a short health and security report to
your phone. The language model runs locally with [Ollama](https://ollama.com),
so no log data is sent to an AI provider.

The project was built for the Linux Server course at Haaga-Helia University of
Applied Sciences.

## How it works

```mermaid
flowchart LR
    T[systemd timer<br>07:30 daily] --> O[Orchestrator<br>plain Python]
    O --> S[System agent<br>4 tools]
    O --> C[Security agent<br>4 tools]
    S --> W[Writer agent<br>no tools]
    C --> W
    W --> R[Report file<br>/var/lib/vahti/reports]
    W --> N[ntfy push<br>to phone]
    S -.-> L[(Ollama<br>127.0.0.1:11434)]
    C -.-> L
    W -.-> L
```

| Agent | Tools it may call |
|---|---|
| System | `disk_usage`, `memory_and_load`, `failed_services`, `journal_errors` |
| Security | `ssh_logins`, `firewall_status`, `listening_ports`, `pending_updates` |
| Writer | none - it only merges the two lists of findings |

A second mode, `--mode single`, gives all eight tools to one agent. The `bench`
command runs both modes and compares time, tool-calling errors and detection
rate.

## Security model

Giving a language model access to a server is risky, so the agent is boxed in
on four levels:

1. **No free commands.** The model can only pick one of eight tool names. Each
   tool runs a fixed argument list without a shell. The only value the model
   can supply is a number of hours, which is validated and clamped.
2. **Unprivileged user.** Everything runs as the system user `vahti`, which has
   no password and no login shell. It is a member of `adm` and
   `systemd-journal` so that it can read logs.
3. **sudoers whitelist.** Exactly one root command is allowed:
   `/usr/sbin/ufw status` (see `sudoers/vahti`).
4. **systemd sandbox.** The service sees `/usr`, `/boot` and `/etc` read-only,
   cannot see `/home`, and gets a private `/tmp`.

The program itself lives in `/opt/vahti` and is owned by root, so the agent
cannot change its own code. Every report ends with the raw tool output, so a
human can check what the model claimed. Because the severity labels written by
the model are not reliable, every report and notification starts with a list
of checks computed by the code without any AI; the notification title and
priority follow that list, and the AI text is shown below it.

## Requirements

- Ubuntu Server 22.04 or newer (tested in a VirtualBox VM)
- 8 GB RAM and 4 CPU cores recommended; with 4 GB the installer picks a smaller model
- about 5 GB of free disk space
- no GPU needed

## Install

```bash
git clone https://github.com/rftraining/vahti.git
cd vahti
sudo ./install.sh
```

The installer prints an ntfy topic. Install the ntfy app on your phone and
subscribe to that topic to receive the reports.

### How the installer chooses the model

1. From the RAM: `qwen2.5:3b`, or `qwen2.5:1.5b` below about 5.5 GB.
2. From the measured speed: after the download it runs a short test prompt
   (`vahti speed`). If the model produces fewer than 5 tokens per second, or
   the test fails, the installer downloads `qwen2.5:1.5b`, uses it and says why.

```bash
sudo MIN_TOKENS_PER_S=8 ./install.sh      # stricter speed limit
sudo MODEL=qwen2.5:3b ./install.sh        # your choice, no automatic fallback
```

A model named in an existing `/etc/vahti/vahti.conf` is also kept; the
installer then only warns if it is slow. A new configuration gets
`num_thread` set to the number of CPU cores minus one, so that the model does
not occupy every core. The installer also warns if the kernel log contains
"soft lockup" messages, a sign that the VM has more virtual CPUs than the host
can serve.

## Use

```bash
sudo -u vahti vahti tools            # raw tool output, no AI (permission test)
sudo -u vahti vahti check            # is Ollama running, is the model there?
sudo -u vahti vahti speed            # model speed in tokens per second
sudo -u vahti vahti run              # multi-agent report + notification
sudo -u vahti vahti run --mode single --no-notify
sudo -u vahti vahti bench --runs 3   # compare both modes
sudo -u vahti vahti stats            # table of all recorded runs
systemctl list-timers vahti.timer    # when is the next automatic run?
journalctl -u vahti.service          # output of the automatic runs
```

Settings are in `/etc/vahti/vahti.conf`. `num_thread` in the `[llm]` section
sets how many CPU threads the model uses (0 lets Ollama decide).

## Test it

```bash
python3 -m unittest discover -s tests -v      # parser and client unit tests

./tests/scenarios/ssh_failures.sh             # 12 failed SSH logins
sudo ./tests/scenarios/failed_service.sh      # a service that fails
sudo ./tests/scenarios/disk_fill.sh           # root disk to 90 %
sudo -u vahti vahti bench --runs 3 \
     --expect intruder --expect vahti-test-fail --expect threshold
sudo ./tests/scenarios/cleanup.sh
```

`--expect` words are searched in the AI-written part of the report; the
`detected` column of `vahti stats` shows how many were found.

For development without a model there is a fake Ollama server in
`tests/mock_ollama.py`.

## Known limits

- A 3-billion-parameter model on CPU needs minutes, not seconds.
- Small models sometimes skip tools or break the report format. Vahti counts
  these cases and falls back to running the tools itself, but it cannot
  guarantee that the written summary is complete. Always check the appendix.
- Reports sent through the public ntfy.sh server leave the machine. The topic
  name is the only protection; self-host ntfy for anything sensitive.

## Uninstall

```bash
sudo ./uninstall.sh          # keep reports
sudo ./uninstall.sh --purge  # remove the user and reports as well
```

## License

MIT
