"""Render the Homebrew formula for a release from its .sha256 files.

    python packaging/render_formula.py VERSION OWNER/REPO DIST_DIR > Formula/labflow.rb

DIST_DIR must hold labflow-VERSION-{darwin,linux}-{arm64,x86_64}.tar.gz.sha256.
The formula installs the prebuilt bundle, so users need neither Python nor a build.
"""

from __future__ import annotations

import sys
from pathlib import Path

TEMPLATE = '''class Labflow < Formula
  desc "Agent-native research workflow CLI for running experiments on remote servers"
  homepage "https://labflow.huyang.ai"
  version "{version}"
  license "MIT"

  on_macos do
    on_arm do
      url "{base}/labflow-{version}-darwin-arm64.tar.gz"
      sha256 "{darwin_arm64}"
    end
    on_intel do
      url "{base}/labflow-{version}-darwin-x86_64.tar.gz"
      sha256 "{darwin_x86_64}"
    end
  end

  on_linux do
    on_arm do
      url "{base}/labflow-{version}-linux-arm64.tar.gz"
      sha256 "{linux_arm64}"
    end
    on_intel do
      url "{base}/labflow-{version}-linux-x86_64.tar.gz"
      sha256 "{linux_x86_64}"
    end
  end

  def install
    libexec.install Dir["*"]
    bin.install_symlink libexec/"labflow"
  end

  test do
    assert_match version.to_s, shell_output("#{{bin}}/labflow --version")
    system bin/"labflow", "init", testpath/"ws"
    assert_path_exists testpath/"ws/labflow.yaml"
  end
end
'''

TARGETS = ["darwin-arm64", "darwin-x86_64", "linux-arm64", "linux-x86_64"]


def main(version: str, repo: str, dist: str) -> str:
    version = version.removeprefix("v")
    shas = {}
    for target in TARGETS:
        f = Path(dist) / f"labflow-{version}-{target}.tar.gz.sha256"
        sha = f.read_text().split()[0]
        if len(sha) != 64:
            raise SystemExit(f"bad checksum in {f}")
        shas[target.replace("-", "_")] = sha
    base = f"https://github.com/{repo}/releases/download/v{version}"
    return TEMPLATE.format(version=version, base=base, **shas)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    sys.stdout.write(main(*sys.argv[1:]))
