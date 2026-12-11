"""Cortex test suite package.

Making ``tests`` a regular package (rather than an implicit namespace package)
keeps ``Cortex.tests`` importable as its own package even when an unrelated
``tests`` package is installed into site-packages by a third-party dependency.

FRG-045: the suite's conftest now imports as ``Cortex.tests.conftest`` (the
agent root carries ``__init__.py``), so a full-repo pytest collection no
longer collides with the other agents' ``tests.conftest`` modules. Test
modules import helpers as ``from Cortex.tests.conftest import ...``.
"""
