import re
from pathlib import Path

from hpthub.http import USER_AGENT

ROOT = Path(__file__).resolve().parent.parent
TEXT_FILES = [p for pattern in ("*.py", "*.yml", "*.md", "*.html") for p in ROOT.rglob(pattern)
              if ".venv" not in p.parts and ".git" not in p.parts and "data" not in p.parts]


def test_the_crawler_user_agent_links_to_this_repo():
    assert "https://github.com/Moqri-Lab/hospitals" in USER_AGENT


def test_no_file_points_to_the_old_repo_name():
    old_name = "moqri/" + "hpt-hub"  # built in two parts so this file does not match itself
    stale = [str(p.relative_to(ROOT)) for p in TEXT_FILES if old_name in p.read_text(errors="ignore")]
    assert stale == []


def test_the_home_page_has_a_description_and_open_graph_tags():
    html = (ROOT / "index.html").read_text()
    head = html.split("</head>")[0]
    for tag in ('name="description"', 'property="og:title"', 'property="og:description"', 'property="og:url"'):
        assert tag in head, tag
