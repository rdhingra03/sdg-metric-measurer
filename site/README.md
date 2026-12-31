# Local preview of the site

An unofficial preview, not for publishing as it stands. The configuration comes
from `GSA/sdg-indicators-usa`, without the government banner, contacts or analytics.

    python scripts/build_site.py          # build data and site
    python scripts/build_site.py --serve  # build, then serve on http://127.0.0.1:4000

It needs Ruby with the gems in `site/Gemfile`, and a Python that has `sdg-build`
installed (see `open_sdg/requirements.txt`). Set `SDG_BUILD_PYTHON` to that
Python if it is not the one running the script. `sdg-build` needs pandas 1.x,
which has no build for Python 3.13.

The map stylesheet the theme loads from bowercdn.net did not arrive in the Claude
app preview pane, which left pages blank there. Edge renders them.
