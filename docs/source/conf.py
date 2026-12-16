# Configuration file for the Sphinx documentation builder.
#
# This file only contains a selection of the most common options. For a full
# list see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html

# -- Path setup --------------------------------------------------------------

# If extensions (or modules to document with autodoc) are in another directory,
# add these directories to sys.path here. If the directory is relative to the
# documentation root, use os.path.abspath to make it absolute, like shown here.
#
# import os
# import sys
# sys.path.insert(0, os.path.abspath('.'))
# -- Project information -----------------------------------------------------

project = 'dt4acc'
copyright = '2026, Helmholtz Zentrum Berlin'
author = 'Waheedullah Sulaiman Khail, Pierre Schnizer, Guillaume Pichon'

# The full version, read from the installed package (the CI build installs
# dt4acc, so importlib.metadata sees it); fallback for read-only checkouts.
try:
    from importlib.metadata import version as _pkg_version
    release = _pkg_version('dt4acc')
except Exception:  # pragma: no cover
    release = 'unknown'


# -- General configuration ---------------------------------------------------

# Add any Sphinx extension module names here, as strings. They can be
# extensions coming with Sphinx (named 'sphinx.ext.*') or your custom
# ones.
extensions = [
  'sphinx.ext.autodoc',
  "sphinx.ext.autosummary",
  'sphinx.ext.napoleon',
  'sphinx.ext.intersphinx',
  'sphinx.ext.todo',
  'sphinx.ext.viewcode',
  'sphinx.ext.mathjax',
  "myst_parser",
  "sphinx_autodoc_typehints",
  "sphinx_copybutton",
  "sphinx_design",
   "numpydoc",
]
autosummary_generate = False
numpydoc_show_class_members = False

# Heading slugs in the GitHub anchor style, so the cross links written for
# GitHub (e.g. [#1-which-twin] in the BESSY II guide's table of contents)
# resolve on the docs site too. Named preset from myst_parser.slugs.
# myst_heading_anchors must be > 0: at 0, myst does not compute heading
# slugs at all, so no anchor cross-reference can resolve.
myst_heading_slug_func = "github"
myst_heading_anchors = 2

# Napoleon settings
napoleon_google_docstring = True
napoleon_numpy_docstring = True
napoleon_include_init_with_doc = False
napoleon_include_private_with_doc = False
napoleon_include_special_with_doc = True
napoleon_use_admonition_for_examples = False
napoleon_use_admonition_for_notes = False
napoleon_use_admonition_for_references = False
napoleon_use_ivar = True
napoleon_use_param = True
napoleon_use_rtype = True


autodoc_default_options = {
    "members": True,
    "undoc-members": False,
    "show-inheritance": True,
}

# List of patterns, relative to source directory, that match files and
# directories to ignore when looking for source files.
# This pattern also affects html_static_path and html_extra_path.
exclude_patterns = ['_build', 'Thumbs.db', '.DS_Store']

# The name of the Pygments (syntax highlighting) style to use.
pygments_style = 'sphinx'

# If true, `todo` and `todoList` produce output, else they produce nothing.
todo_include_todos = True

# myst_heading_slug_func is a callable and cannot be pickled into the
# environment cache; the warning is harmless (fresh CI builds anyway).
suppress_warnings = ["config.cache"]


# -- Options for HTML output -------------------------------------------------

# The theme to use for HTML and HTML Help pages.  See the documentation for
# a list of builtin themes.
#
# html_theme = 'alabaster'
html_theme = "furo"

intersphinx_mapping = {
    #'python': ('https://docs.python.org/3.6', None),
    'numpy': ('http://docs.scipy.org/doc/numpy/', None),
    'scipy': ('http://docs.scipy.org/doc/scipy/reference/', None),
    # 'lat2db': ('http://docs.scipy.org/doc/scipy/reference/', None),
}
