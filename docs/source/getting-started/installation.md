# Installation

ogm-fetch needs Python 3.12 or later. It has not been released on PyPI yet, so it is installed from
GitHub, at a released version given by its tag.

With [uv](https://docs.astral.sh/uv/):

```bash
uv add "ogm-fetch @ git+https://github.com/OpenGeomorph/ogm-fetch@v0.1.0"
```

With pip:

```bash
pip install "ogm-fetch @ git+https://github.com/OpenGeomorph/ogm-fetch@v0.1.0"
```

Without the tag, the latest state of `main` is installed, which may change at any time. The
releases are listed on [GitHub](https://github.com/OpenGeomorph/ogm-fetch/releases) and in the
{doc}`changelog <../reference/changelog>`.

Check the installation:

```python
import ogm_fetch

print(ogm_fetch.__version__)
```
