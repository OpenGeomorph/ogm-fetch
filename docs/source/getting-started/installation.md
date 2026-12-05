# Installation

ogm-fetch needs Python 3.12 or later. It has not been released yet, so the latest state of `main`
is installed from GitHub, which may change at any time.

With [uv](https://docs.astral.sh/uv/):

```bash
uv add "ogm-fetch @ git+https://github.com/OpenGeomorph/ogm-fetch"
```

With pip:

```bash
pip install "ogm-fetch @ git+https://github.com/OpenGeomorph/ogm-fetch"
```

Check the installation:

```python
import ogm_fetch

print(ogm_fetch.__version__)
```
