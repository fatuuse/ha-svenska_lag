"""Tests against a real Home Assistant, via pytest-homeassistant-custom-component.

Kept apart from tests/, whose tests stub Home Assistant out. The two sets
cannot share a pytest process: tests/ installs fake homeassistant modules.
"""
