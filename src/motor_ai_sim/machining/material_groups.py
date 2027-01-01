"""One vocabulary for selection and tool/rate families; unknown stays unknown."""
import re

STEEL_PATTERN = r"steel|stainless|\b(?:40Cr|42CrMo4|C45|Cr12\w*|SKD11|D2|S235(?:[A-Z]\w*)?|S355(?:[A-Z]\w*)?|Q235(?:[A-Z]\w*)?|1\.\d{4})\b|\b45#"
ALUMINIUM_PATTERN = r"alumin(?:ium|um)?|\b(?:6061|6082|7075|2024)\b"
OTHER_MACHINABLE_PATTERN = r"bronze|brass|titanium|copper alloy|\b(?:POM|PEEK)\b"
STEEL = re.compile(STEEL_PATTERN, re.I)
ALUMINIUM = re.compile(ALUMINIUM_PATTERN, re.I)
MACHINABLE = re.compile('|'.join((STEEL_PATTERN, ALUMINIUM_PATTERN, OTHER_MACHINABLE_PATTERN)), re.I)


def material_group(material):
    text = str(material)
    if STEEL.search(text): return 'steel'
    if ALUMINIUM.search(text): return 'aluminium'
    raise ValueError('No tool material group for ' + text)


def has_group(material):
    text = str(material)
    return bool(STEEL.search(text) or ALUMINIUM.search(text))
