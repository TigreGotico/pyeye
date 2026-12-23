# Security

pyeye runs N3 rules. A rule can call a builtin that reads a local file or
downloads a URL. When the caller permits it, a rule can also run a command. This
page states what each of these builtins can do and how to run rules that you do
not trust.

Namespace prefixes on this page:

- `e:` = `http://eulersharp.sourceforge.net/2003/03swap/log-rules#`
- `log:` = `http://www.w3.org/2000/10/swap/log#`

`tests/test_security.py` tests the behaviour that this page describes.

## Builtins with system access

| Builtin | Capability | Default |
| :--- | :--- | :--- |
| `e:exec` | Runs an allowlisted command and returns its exit code | Off |
| `log:shell` | Runs an allowlisted command and returns its stdout | Off |
| `e:fileString` | Reads any local file that the process can read | On |
| `log:ask` | Sends an HTTP or HTTPS GET request and returns the start of the body | On |

## Command execution

Rules cannot run commands by default. A rule that calls `e:exec` or `log:shell`
raises `ShellDisabledError`, and no process starts.

To permit commands, pass `allow_shell=True` to `execute()` or `Engine()`, or
`--allow-shell` to the `pyeye` command. Do this only for rules that you trust.

With the switch on, these limits apply:

- The command runs without a shell.
- A command that runs longer than 30 seconds or prints more than 1 MiB is
  stopped. It gives the same result as a refused program.
- The program must be on the allowlist below. Another program does not start:
  `e:exec` returns `-1` and `log:shell` returns an empty string.
- The program must be a bare name, which the system finds through `PATH`. A path
  such as `/tmp/x/cat` is refused.

```
echo, uname, whoami, id, uptime,
cat, head, tail, wc, ls, stat, md5sum, sha256sum,
grep, tr, cut, bc, expr, df, free, ps
```

The allowlist leaves out programs that can start other programs, write files,
change the system or open network connections: `awk`, `find`, `sed`, `sort`,
`file`, `uniq`, `date`, `hostname`, `curl`, `wget`, `ping`, `dig` and
`nslookup`.

The allowlist does not limit what a program reads. `cat`, `head` and `grep` can
print any file that the pyeye process can read.

## Downloads

`log:ask` downloads a URL. `execute()` also downloads each `http://` or
`https://` entry in `data_paths`, `rule_paths` and `query_paths`. The same checks
apply to all of them:

- Only `http` and `https` URLs are downloaded.
- pyeye resolves the host name and refuses the URL when any of its addresses is
  not public. Loopback, private, link-local, shared and multicast addresses are
  not public. An IPv6 address must be a global unicast address, or contain a
  public IPv4 address in the mapped, 6to4 or NAT64 form.
- pyeye connects to the address that it checked. It does not resolve the name a
  second time.
- Each redirect target goes through the same checks. A download follows at most
  five redirects.
- For `https`, the certificate must be valid and must name the host.
- One time limit of 30 seconds covers the whole download: connection, headers,
  body and redirects. The name lookup has the time limit of the system resolver.
- A body that ends before its declared length, or in the middle of a chunked
  body, raises `FetchError`. pyeye cannot detect a cut body when the server
  declares no length.
- A document larger than 10 MiB raises `FetchError`. `log:ask` returns at most
  the first 10,000 bytes.

A refused or failed document raises `FetchError`, and `cache_dir` does not keep
it. A refused or failed `log:ask` does not match.

pyeye ignores the proxy environment variables, because a proxy resolves the host
name itself.

## Rules that you do not trust

1. Leave `allow_shell` off.
2. Remove the builtins that read files and URLs. The `builtins` argument replaces
   the default set, so a builtin that is not in the dict does not run.
3. Pass only local paths or strings as input.
4. Set `timeout_seconds`, `max_steps` and `limit_answers`. The time limit does not
   stop one long builtin call, for example a slow regular expression or a very
   large power.
5. Run pyeye in a container with no network and few files.

```python
from pyeye import BUILTIN_REGISTRY, execute

UNSAFE = {
    "http://eulersharp.sourceforge.net/2003/03swap/log-rules#exec",
    "http://eulersharp.sourceforge.net/2003/03swap/log-rules#fileString",
    "http://www.w3.org/2000/10/swap/log#shell",
    "http://www.w3.org/2000/10/swap/log#ask",
}
SAFE_BUILTINS = {k: v for k, v in BUILTIN_REGISTRY.items() if k not in UNSAFE}

result = execute(
    data_strings=["@prefix : <http://example.org/> . :a :p :b ."],
    rule_strings=["@prefix : <http://example.org/> . { ?X :p ?Y } => { ?Y :q ?X } ."],
    builtins=SAFE_BUILTINS,
    max_steps=10000,
)
```

## Report a vulnerability

Report a security issue in private. Do not open a public issue.
