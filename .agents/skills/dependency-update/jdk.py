"""Install the checkout's literal SDKMAN Java pin and print its JAVA_HOME."""
import os
from pathlib import Path
import subprocess
import tempfile

from pins import sdkman_pin
from progress import event


class ProvisioningError(RuntimeError):
    pass


def ensure(root):
    rc = root / ".sdkmanrc"
    if rc.is_symlink():
        raise ProvisioningError("Expected a regular .sdkmanrc")
    candidate = sdkman_pin(rc.read_text())["current"]
    sdk = Path(os.environ.get("SDKMAN_DIR", Path.home() / ".sdkman"))
    candidates = Path(os.environ.get("SDKMAN_CANDIDATES_DIR", sdk / "candidates"))
    if not sdk.is_absolute() or not candidates.is_absolute():
        raise ProvisioningError("Use absolute SDKMAN paths")
    home = candidates / "java" / candidate

    def installed():
        return all((home / "bin" / tool).is_file() and os.access(home / "bin" / tool, os.X_OK)
                   for tool in ("java", "javac"))

    if installed():
        return home
    event("install pinned SDKMAN JDK", candidate=candidate, timeoutSeconds=900)
    if not (sdk / "bin/sdkman-init.sh").is_file():
        raise ProvisioningError(f"SDKMAN unavailable; cannot install Java {candidate}")
    # Initialize outside the checkout: SDKMAN auto-env must not interpret other
    # entries in .sdkmanrc. Pass only the validated candidate, never build secrets.
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(PATH=os.environ["PATH"], HOME=tmp, SDKMAN_DIR=str(sdk))
        try:
            subprocess.run(["bash", "--noprofile", "--norc", "-c", '''
source "$SDKMAN_DIR/bin/sdkman-init.sh" || exit 1
export SDKMAN_CANDIDATES_DIR="$2"
sdkman_auto_answer=false
USE=n
sdk install java "$1" <<< n
''', "sdkman", candidate, str(candidates)], cwd=tmp, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=900)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ProvisioningError(f"SDKMAN could not install Java {candidate}") from exc
    if not installed():
        raise ProvisioningError(f"SDKMAN did not provide a complete JDK for {candidate}")
    return home


if __name__ == "__main__":
    print(ensure(Path.cwd()))
