# Sphinx configuration for the fit_changedetector docs, published to GitHub
# Pages by .github/workflows/docs.yml. Build locally with:
#   uv run --group docs sphinx-build -W docs docs/_build

project = "fit_changedetector"

extensions = [
    "myst_parser",
    "sphinx.ext.autodoc",
    "sphinx.ext.napoleon",  # Google style docstrings
    "sphinx_click",
]
# "._*": metadata files macOS writes when editing on a network share
exclude_patterns = ["_build", "._*"]

# keep "--option" as typed in help text and docstrings (smart quotes would turn
# "--" into an en dash)
smartquotes = False

# `name` in docstrings is code, as in Markdown
default_role = "code"

# Python API: show compare(...) rather than fit_changedetector.compare(...), and
# no type hints in signatures (the docstrings give each parameter's type)
add_module_names = False
autodoc_typehints = "none"

html_theme = "sphinx_rtd_theme"
html_title = project
html_show_sourcelink = False
html_show_sphinx = False
html_show_copyright = False
