"""Tests for the catalog name table (PiFinder.catalog_names)."""

import pytest

# Installs the ``_()`` gettext builtin the UI modules rely on. MUST precede any
# ``PiFinder.ui`` import.
import PiFinder.i18n  # noqa: F401

from PiFinder.catalog_names import CATALOG_NAMES, catalog_name_msgid
from PiFinder.composite_object import CompositeObject
from PiFinder.db import objects_db
from PiFinder.ui import menu_structure, object_details
from PiFinder.ui.object_details import UIObjectDetails

# Catalogs that the UI builds at run time. They have no rows in objects.db.
RUN_TIME_CATALOGS = {"PL", "CM"}


def _find_item(items, predicate):
    """Depth-first search of a menu tree for the first item matching predicate."""
    for item in items:
        if predicate(item):
            return item
        found = _find_item(item.get("items", []), predicate)
        if found is not None:
            return found
    return None


def _catalog_entries(menu, group=()):
    """Flatten a catalog menu into (group path, name, catalog code) tuples.

    Sub-menus such as "DSO..." and "Stars..." become part of the group path,
    so the comparison also checks that each catalog sits in the same group.
    """
    entries = []
    for item in menu["items"]:
        if "items" in item:
            entries.extend(_catalog_entries(item, group + (item["name"],)))
        elif "value" in item:
            entries.append((group, item["name"], item["value"]))
    return entries


def _catalog_menus():
    """The Objects > By Catalog and Set Filters > Catalogs menus."""
    menu_items = menu_structure.pifinder_menu["items"]
    by_catalog = _find_item(menu_items, lambda i: i.get("name") == "By Catalog")
    assert by_catalog is not None, "Objects > By Catalog menu not found"
    catalog_filter = _find_item(
        menu_items,
        lambda i: i.get("config_option") == "filter.selected_catalogs" and "items" in i,
    )
    assert catalog_filter is not None, "Set Filters > Catalogs menu not found"
    return by_catalog, catalog_filter


@pytest.mark.smoke
def test_catalog_filter_matches_by_catalog_menu():
    """Every catalog in Objects > By Catalog is also in Set Filters > Catalogs.

    When a catalog is in one menu and not the other, it can be browsed but not
    filtered (or the other way round). Both menus must list the same catalogs,
    with the same names, in the same groups and order (brickbots#711).
    """
    by_catalog, catalog_filter = _catalog_menus()

    browse_entries = _catalog_entries(by_catalog)
    filter_entries = _catalog_entries(catalog_filter)

    assert browse_entries, "By Catalog menu lists no catalogs"
    assert filter_entries == browse_entries


@pytest.mark.smoke
def test_catalog_menus_come_from_the_catalog_name_table():
    """Both catalog menus list the catalog name table, in table order."""
    expected = [
        (() if c.group is None else (c.group,), c.name, c.code) for c in CATALOG_NAMES
    ]
    for menu in _catalog_menus():
        assert _catalog_entries(menu) == expected


@pytest.mark.smoke
def test_wds_is_in_both_catalog_menus():
    """WDS Doubles is in Stars... in both menus (brickbots#711)."""
    for menu in _catalog_menus():
        assert (("Stars...",), "WDS Doubles", "WDS") in _catalog_entries(menu)


@pytest.mark.unit
def test_every_catalog_has_a_name():
    """Each catalog in objects.db, and each run-time catalog, is in the table.

    A catalog that is not in the table is missing from both catalog menus.
    """
    db = objects_db.ObjectsDatabase()
    codes = {row["catalog_code"] for row in db.get_catalogs()}
    db.cursor.execute("SELECT DISTINCT catalog_code FROM catalog_objects;")
    codes |= {row["catalog_code"] for row in db.cursor.fetchall()}
    assert codes, "objects.db lists no catalogs"

    table_codes = {catalog.code for catalog in CATALOG_NAMES}
    assert codes | RUN_TIME_CATALOGS <= table_codes


@pytest.mark.smoke
def test_a_code_has_one_name_and_is_once_in_each_group():
    """A code listed in two groups (NGC, Messier) has the same name in both."""
    names: dict = {}
    placements = set()
    for catalog in CATALOG_NAMES:
        code = catalog.code
        assert names.setdefault(code, catalog.name) == catalog.name, code
        assert (code, catalog.group) not in placements, code
        placements.add((code, catalog.group))


@pytest.mark.smoke
def test_catalog_name_lookup():
    assert catalog_name_msgid("Col") == "Collinder"
    assert catalog_name_msgid("M") == "Messier"
    assert catalog_name_msgid("XYZ") is None


class _FakeCatalogDb:
    def __init__(self, rows):
        self.rows = rows

    def get_catalog_objects_by_object_id(self, object_id):
        return self.rows


@pytest.mark.smoke
def test_object_details_labels_other_listings_by_catalog_name(monkeypatch):
    """Other listings are labeled "<catalog display name> <sequence>".

    A code that is not in the table keeps the code as its label.
    """
    rows = [
        {"id": 1, "catalog_code": "NGC", "sequence": 869, "description": "home"},
        {"id": 2, "catalog_code": "Col", "sequence": 24, "description": "col text"},
        {"id": 3, "catalog_code": "XYZ", "sequence": 5, "description": "xyz text"},
    ]
    monkeypatch.setattr(object_details, "_catalog_db", lambda: _FakeCatalogDb(rows))
    details = UIObjectDetails.__new__(UIObjectDetails)
    details.object = CompositeObject(object_id=7, catalog_code="NGC", sequence=869)

    assert details._other_catalog_descriptions() == {
        "Collinder 24": "col text",
        "XYZ 5": "xyz text",
    }
