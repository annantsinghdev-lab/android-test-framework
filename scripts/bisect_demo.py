"""git bisect demo: find the ONE commit (out of 20) that broke the counter.

What it does (in a throwaway folder, your repo is not touched):
  1. creates a new git repo with Counter.java + a tiny check program;
  2. makes 20 commits; commit #13 secretly changes "+ 1" into "+ 2";
  3. runs `git bisect run` with the check as the oracle;
  4. prints the commit git found.

git bisect = binary search over history: 20 commits need only ~5 test runs
(log2(20) ~ 4.3), 1000 commits only ~10. That is why it scales to an OS tree.

Run:  python scripts/bisect_demo.py           (needs git and a JDK: javac/java)

On the real app the oracle would be the on-device test suite:
    git bisect start <bad> <good>
    git bisect run ./gradlew connectedAndroidTest
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

COUNTER = """public class Counter {{
    private int value = 0;
    // revision {rev}
    public int increment() {{ value = value {op}; return value; }}
}}
"""

CHECK = """public class Check {
    public static void main(String[] a) {
        Counter c = new Counter();
        c.increment();
        if (c.increment() != 2) { System.out.println("BUG: counter skipped a number"); System.exit(1); }
        System.out.println("ok");
    }
}
"""

# Exit 0 = good commit, 1-127 (except 125) = bad, 125 = cannot test (skip)
ORACLE = """import subprocess, sys, tempfile
out = tempfile.mkdtemp()
if subprocess.run(["javac", "-d", out, "Counter.java", "Check.java"]).returncode != 0:
    sys.exit(125)
sys.exit(subprocess.run(["java", "-cp", out, "Check"]).returncode)
"""

BAD_COMMIT = 13


def git(*args, cwd, capture=False):
    r = subprocess.run(["git", *args], cwd=cwd, text=True, check=True,
                       capture_output=capture)
    return r.stdout.strip() if capture else ""


def main():
    for tool in ("git", "javac", "java"):
        if not shutil.which(tool):
            sys.exit(f"'{tool}' not found on PATH")
    repo = Path(tempfile.mkdtemp(prefix="bisect-demo-"))
    git("init", "-q", cwd=repo)
    git("config", "user.email", "demo@example.com", cwd=repo)
    git("config", "user.name", "Bisect Demo", cwd=repo)
    (repo / "Check.java").write_text(CHECK)
    (repo / "oracle.py").write_text(ORACLE)

    for i in range(1, 21):
        op = "+ 2" if i >= BAD_COMMIT else "+ 1"
        (repo / "Counter.java").write_text(COUNTER.format(rev=i, op=op))
        git("add", "-A", cwd=repo)
        msg = f"commit {i:02d}: " + ("refactor increment (oops)" if i == BAD_COMMIT else "small change")
        git("commit", "-q", "-m", msg, cwd=repo)

    first = git("rev-list", "--max-parents=0", "HEAD", cwd=repo, capture=True)
    print(f"repo: {repo}\n20 commits created. Known good: commit 01, known bad: HEAD (commit 20)\n")
    git("bisect", "start", "HEAD", first, cwd=repo)
    result = subprocess.run(["git", "bisect", "run", sys.executable, "oracle.py"], cwd=repo,
                            text=True, capture_output=True)
    print(result.stdout)
    lines = [l for l in result.stdout.splitlines() if "is the first bad commit" in l]
    git("bisect", "reset", cwd=repo)
    if not lines:
        print(result.stderr)
        sys.exit("bisect did not finish")
    sha = lines[0].split()[0]
    steps = result.stdout.count("running ")
    found = git("log", "--format=%s", "-1", sha, cwd=repo, capture=True)
    print(f"oracle runs needed: {steps} (out of 20 commits)")
    print(f"git bisect says the first bad commit is: {found}")
    shutil.rmtree(repo, ignore_errors=True)
    return 0 if found.startswith(f"commit {BAD_COMMIT:02d}") else 1


if __name__ == "__main__":
    raise SystemExit(main())
