"""
The catalog name table: each catalog code with its catalog display name and
the menu group it is listed in.

This table is the single source for the Objects > By Catalog menu, the
Set Filters > Catalogs menu and the catalog labels on the object details
screen. The names are English msgids. They are extracted for translation here
and translated where they are shown.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


# override locally the gettext marker function, i.e. the strings are not translated on load, but extracted. See `del _` below the table.
def _(key: str) -> str:
    return key


@dataclass(frozen=True)
class NamedCatalog:
    """One catalog in the catalog name table."""

    code: str  # catalog code, e.g. "Col"
    name: str  # catalog display name (English msgid), e.g. "Collinder"
    group: Optional[str] = None  # submenu name (msgid); None = top level


DSO = _("DSO...")
STARS = _("Stars...")

# The table is in menu order. A group submenu is placed where its first catalog
# is. NGC and Messier are in the table twice: at the top level and in DSO.
CATALOG_NAMES: Tuple[NamedCatalog, ...] = (
    NamedCatalog("PL", _("Planets")),
    NamedCatalog("CM", _("Comets")),
    NamedCatalog("NGC", _("NGC")),
    NamedCatalog("M", _("Messier")),
    NamedCatalog("Abl", _("Abell Pn"), DSO),
    NamedCatalog("Arp", _("Arp Galaxies"), DSO),
    NamedCatalog("B", _("Barnard"), DSO),
    NamedCatalog("C", _("Caldwell"), DSO),
    NamedCatalog("Col", _("Collinder"), DSO),
    NamedCatalog("EGC", _("E.G. Globs"), DSO),
    NamedCatalog("Har", _("Harris Globs"), DSO),
    NamedCatalog("H", _("Herschel 400"), DSO),
    NamedCatalog("IC", _("IC"), DSO),
    NamedCatalog("Lyn", _("Lynga Opn Cl"), DSO),
    NamedCatalog("M", _("Messier"), DSO),
    NamedCatalog("NGC", _("NGC"), DSO),
    NamedCatalog("PK", _("PK Planetary"), DSO),
    NamedCatalog("Sh2", _("Sharpless"), DSO),
    NamedCatalog("Ta2", _("TAAS 200"), DSO),
    NamedCatalog("Str", _("Bright Named"), STARS),
    NamedCatalog("Nam", _("Named Stars"), STARS),
    NamedCatalog("SaM", _("SAC Doubles"), STARS),
    NamedCatalog("SaA", _("SAC Asterisms"), STARS),
    NamedCatalog("SaR", _("SAC Red Stars"), STARS),
    NamedCatalog("RDS", _("RASC Doubles"), STARS),
    NamedCatalog("WDS", _("WDS Doubles"), STARS),
    NamedCatalog("TLK", _("TLK 90 Variables"), STARS),
)

# Remove local definition and reactivate the global gettext function (that translates)
del _

_NAME_BY_CODE: Dict[str, str] = {}
for _catalog in CATALOG_NAMES:
    _NAME_BY_CODE.setdefault(_catalog.code, _catalog.name)
del _catalog


def catalog_name_msgid(catalog_code: str) -> Optional[str]:
    """The untranslated catalog display name, or None for an unknown code."""
    return _NAME_BY_CODE.get(catalog_code)


def catalog_menu_items(
    leaf: Dict[str, Any], submenu: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """
    Menu items for all catalogs, in table order. ``leaf`` holds the extra keys
    of a catalog item, ``submenu`` the extra keys of a group item ("DSO...").
    Names stay msgids: UITextMenu translates them when it draws them.
    """
    items: List[Dict[str, Any]] = []
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for catalog in CATALOG_NAMES:
        item = {"name": catalog.name, **leaf, "value": catalog.code}
        if catalog.group is None:
            items.append(item)
            continue
        if catalog.group not in groups:
            groups[catalog.group] = []
            items.append(
                {"name": catalog.group, **submenu, "items": groups[catalog.group]}
            )
        groups[catalog.group].append(item)
    return items
