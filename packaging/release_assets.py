"""Make the documentation ZIP, the LGPL sources ZIP and SHA256SUMS.txt for a release.

Run after ``build.py`` has produced the signed setup and portable ZIP:

    python packaging\\release_assets.py --output <build output folder>

The documentation ZIP holds every user-facing Markdown document rendered with
pandoc as accessible HTML (a skip link and one main landmark) and as EPUB.
Links between documents point at the rendered copies; links to other files in
the repository point at GitHub.

The LGPL sources ZIP (``lgpl_sources.py``) holds the source of the LGPL DLLs the
build ships; its downloads are pinned by SHA-256 and cached in ``work``.
Nothing is uploaded.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/Community-Access/perspective-meetings-windows/blob/main/"
DOCUMENTS = (
    "ACCESSIBILITY.md", "ANNOUNCEMENT.md", "ANNOUNCEMENT-2.0.md", "CHANGELOG.md",
    "CONTRIBUTING.md", "KEYBOARD-REFERENCE.md", "PRIVACY.md", "README.md",
    "RELEASE-NOTES.md", "THIRD-PARTY-NOTICES.md", "USER-GUIDE.md", "WHATS-NEW.md",
    "docs/behavior.md", "docs/testing.md", "docs/transfer.md", "packaging/README.md",
)
NOTICES = "THIRD-PARTY-NOTICES.md"
APPLICATION = Path("dist") / "Perspective Meetings"
BEFORE_BODY = ('<a class="skip-link" href="#main-content">Skip to main content</a>\n'
               '<main id="main-content" tabindex="-1">\n')
AFTER_BODY = "</main>\n"
STYLE = """<style>
.skip-link { position: absolute; left: -10000px; }
.skip-link:focus { position: static; }
</style>
"""
LINK_FILTER = r"""
local documents = {}
for name in string.gmatch(PM_DOCUMENTS, "[^;]+") do documents[name] = true end

local function resolve(base, target)
  local parts = {}
  for part in string.gmatch(base, "[^/]+") do table.insert(parts, part) end
  for part in string.gmatch(target, "[^/]+") do
    if part == ".." then table.remove(parts) elseif part ~= "." then table.insert(parts, part) end
  end
  return table.concat(parts, "/")
end

function Link(link)
  local target = link.target
  if target:match("^%a[%w+.-]*:") or target:match("^#") then return link end
  local path, anchor = target:match("^([^#]*)(#?.*)$")
  local here = PM_DIR
  local full = resolve(here, path)
  if documents[full] then
    local rendered = path:gsub("%.md$", PM_EXT)
    link.target = rendered .. anchor
  else
    link.target = PM_REPO .. full .. anchor
  end
  return link
end
"""


def app_version() -> str:
    tree = ast.parse((ROOT / "perspective_meetings" / "__init__.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "__version__"
                for target in node.targets):
            return ast.literal_eval(node.value)
    raise RuntimeError("perspective_meetings.__version__ is missing.")


def title_of(markdown: str, fallback: str) -> str:
    match = re.search(r"^# (.+)$", markdown, re.MULTILINE)
    return match.group(1).strip() if match else fallback


def render(pandoc: str, source: str, destination: Path, work: Path,
           path: Path | None = None) -> None:
    path = path or ROOT / source
    text = path.read_text(encoding="utf-8")
    title = title_of(text, Path(source).stem)
    folder = str(Path(source).parent.as_posix())
    folder = "" if folder == "." else folder
    for extension, extra in ((".html", ["-t", "html5", "-s",
                                        "--include-before-body", str(work / "before.html"),
                                        "--include-after-body", str(work / "after.html"),
                                        "--include-in-header", str(work / "style.html"),
                                        "--metadata", f"pagetitle={title}"]),
                             (".epub", ["-t", "epub3", "--metadata", f"title={title}"])):
        filter_path = work / f"links{extension}.lua"
        documents = ";".join(DOCUMENTS)
        filter_path.write_text(
            f'PM_DOCUMENTS = "{documents}"\nPM_DIR = "{folder}"\n'
            f'PM_EXT = "{extension}"\nPM_REPO = "{REPOSITORY}"\n' + LINK_FILTER,
            encoding="utf-8")
        output = destination / Path(source).with_suffix(extension)
        output.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([pandoc, str(path), "-f", "gfm", *extra,
                        "--metadata", "lang=en", "--lua-filter", str(filter_path),
                        "-o", str(output)], check=True)


def documentation_zip(output: Path, version: str, pandoc: str) -> Path:
    archive = output / f"Perspective-Meetings-{version}-documentation.zip"
    if archive.exists():
        raise FileExistsError(f"{archive} already exists.")
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        (work / "before.html").write_text(BEFORE_BODY, encoding="utf-8")
        (work / "after.html").write_text(AFTER_BODY, encoding="utf-8")
        (work / "style.html").write_text(STYLE, encoding="utf-8")
        rendered = work / "rendered"
        notices = third_party_notices(output, work)
        for source in DOCUMENTS:
            render(pandoc, source, rendered, work, notices if source == NOTICES else None)
        with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(rendered.rglob("*")):
                if item.is_file():
                    zf.write(item, item.relative_to(rendered).as_posix())
    return archive


def third_party_notices(output: Path, work: Path) -> Path:
    """The notices for exactly what this build ships, regenerated from it."""
    import sys

    application = output / APPLICATION
    if not (application / "licenses").is_dir():
        raise FileNotFoundError(f"Build licences missing: {application / 'licenses'}")
    sys.path.insert(0, str(ROOT / "packaging"))
    from third_party_notices import write_markdown_notices

    return write_markdown_notices(application, application / "licenses", work / NOTICES)


def asset_names(version: str) -> list[str]:
    return [f"Perspective-Meetings-{version}-setup.exe",
            f"Perspective-Meetings-{version}-portable.zip",
            f"Perspective-Meetings-{version}-documentation.zip",
            f"Perspective-Meetings-{version}-lgpl-sources.zip"]


def lgpl_sources_zip(output: Path, version: str) -> Path:
    import sys

    sys.path.insert(0, str(ROOT / "packaging"))
    from lgpl_sources import sources_zip

    return sources_zip(output, version, output / APPLICATION,
                       output / "work" / "lgpl-sources-cache")


def checksums(output: Path, version: str) -> Path:
    names = asset_names(version)
    lines = []
    for name in names:
        path = output / name
        if not path.is_file():
            raise FileNotFoundError(f"Release asset missing: {path}")
        lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {name}\n")
    target = output / "SHA256SUMS.txt"
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        stream.writelines(lines)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, required=True,
                        help="the build output folder that holds the setup and portable ZIP")
    parser.add_argument("--pandoc", default=shutil.which("pandoc"),
                        help="path to pandoc (default: found on PATH)")
    args = parser.parse_args()
    if not args.pandoc:
        parser.error("pandoc was not found; install it or pass --pandoc.")
    version = app_version()
    output = args.output.resolve()
    print(documentation_zip(output, version, args.pandoc))
    print(lgpl_sources_zip(output, version))
    print(checksums(output, version))


if __name__ == "__main__":
    main()
