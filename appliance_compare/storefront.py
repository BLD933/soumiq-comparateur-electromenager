"""Original appliance illustrations, not photographs of retailer listings."""
from base64 import b64encode
from functools import lru_cache


_DIMENSIONS = {"tag": (40, 40), "appliance": (64, 64), "symbol": (40, 40)}


def vector(svg, style):
    # Streamlit 1.39 sanitizes inline SVG elements, but accepts data images.
    encoded = b64encode(svg.encode()).decode()
    width, height = _DIMENSIONS.get(style, (48, 48))
    return (f'<img class="{style}" width="{width}" height="{height}" aria-hidden="true" '
            f'alt="" src="data:image/svg+xml;base64,{encoded}">')


_MATERIALS = '''<defs>
  <linearGradient id="steel"><stop stop-color="#91a5b9"/><stop offset=".04" stop-color="#c5d3e1"/>
    <stop offset=".32" stop-color="#f9fcff"/><stop offset=".74" stop-color="#d6e0e9"/><stop offset="1" stop-color="#9faec1"/></linearGradient>
  <linearGradient id="enamel" x2=".9" y2="1"><stop stop-color="white"/><stop offset=".6" stop-color="#f2f6ff"/><stop offset="1" stop-color="#b8cadd"/></linearGradient>
  <linearGradient id="glass" x2=".75" y2="1"><stop stop-color="#425875"/><stop offset=".55" stop-color="#132444"/><stop offset="1" stop-color="#0b1733"/></linearGradient>
  <linearGradient id="side" x2="0" y2="1"><stop stop-color="#829ab7"/><stop offset="1" stop-color="#344d74"/></linearGradient>
  <radialGradient id="shade"><stop stop-color="#142862" stop-opacity=".38"/><stop offset="1" stop-color="#203878" stop-opacity="0"/></radialGradient>
</defs>'''

_FRIDGE = '''<ellipse cx="80" cy="263" rx="98" ry="14" fill="url(#shade)"/>
<path d="M7 247h114v16H7z" fill="#172b50"/>
<path d="M114 0l34 12q5 2 5 8v222q0 5-5 7l-34 10z" fill="url(#side)"/>
<rect width="120" height="259" rx="6" fill="url(#steel)"/>
<path d="M2 6q0-4 5-4h106" fill="none" stroke="white" stroke-width="2"/>
<path d="M0 168h120v5H0zM120 168l33-3v5l-33 3z" fill="#263956"/>
<path d="M2 174h116" stroke="white" stroke-width="2"/>
<rect x="9" y="104" width="6" height="53" rx="3" fill="url(#side)"/>
<rect x="9" y="182" width="6" height="38" rx="3" fill="url(#side)"/>
<rect x="85" y="15" width="21" height="4" rx="2" fill="#8193aa"/>
<rect x="45" y="50" width="30" height="53" rx="4" fill="url(#glass)"/>
<path d="M52 60h16m-16 6h9" stroke="#63f0eb" stroke-width="2"/>
<circle cx="60" cy="91" r="4" stroke="#7d94b4" fill="none"/>'''

_BASE = '''<ellipse cx="83" cy="184" rx="101" ry="13" fill="url(#shade)"/>
<path d="M7 175h123v9H7z" fill="#1e3154"/>
<path d="M127 0l32 9q4 1 4 7v150q0 4-4 5l-32 9z" fill="url(#side)"/>
<rect width="134" height="180" rx="5" fill="url(#enamel)"/>
<path d="M1 35h132" stroke="#98afc3"/>
<rect x="6" y="7" width="37" height="20" rx="2" fill="white" stroke="#d6e2ef"/>
<path d="M10 20h29l-3 4H13z" fill="#a2b4c8"/>
<circle cx="65" cy="17" r="12" fill="url(#steel)" stroke="#9caec7"/>
<path d="M65 7v6" stroke="#36496d" stroke-width="2"/>
<rect x="87" y="7" width="40" height="20" rx="2" fill="url(#glass)"/>
<path d="M94 14h14m-14 5h6m14-5h6" stroke="#74eaf6" stroke-width="2"/>'''

_WASHER = _BASE + '''<circle cx="67" cy="100" r="55" fill="url(#steel)" stroke="#b4c3d3"/>
<circle cx="67" cy="100" r="49" fill="#0e1c36"/>
<circle cx="67" cy="100" r="42" fill="url(#glass)" stroke="#516788" stroke-width="3"/>
<circle cx="67" cy="100" r="33" stroke="#223b60" stroke-width="6" fill="none"/>
<path d="M30 106q31-19 55 7l-33 23q-17-7-22-30" fill="#587fa3"/>
<path d="M34 115q30 10 49-5l20-16q4 31-22 41-29 10-47-20" fill="#17467b"/>
<path d="M40 86q8-17 29-17" stroke="#f4fbff" opacity=".72" stroke-width="6" fill="none" stroke-linecap="round"/>
<path d="M87 126q11-8 11-23" stroke="#92c3df" stroke-width="3" fill="none"/>
<rect x="104" y="155" width="21" height="16" rx="3" fill="none" stroke="#9db3ce"/>'''

_DISHWASHER = _BASE + '''<path d="M1 36h132v139H1z" fill="url(#steel)"/>
<path d="M29 46h76l-5 9H34z" fill="url(#side)"/>
<path d="M2 162h130v16H2z" fill="#647998"/>
<path d="M12 169h110" stroke="#354b68" stroke-width="5" stroke-dasharray="2 3"/>'''

_OVEN = '''<ellipse cx="90" cy="132" rx="107" ry="12" fill="url(#shade)"/>
<path d="M130 5h34v119l-30 6z" fill="#233956"/>
<rect width="138" height="130" rx="4" fill="url(#glass)"/>
<rect width="138" height="31" rx="3" fill="url(#steel)"/>
<rect x="46" y="5" width="46" height="21" rx="2" fill="#182945"/>
<path d="M53 13h12m5 0h11m-28 5h9" stroke="#ffb963" stroke-width="2"/>
<g fill="url(#glass)" stroke="white"><circle cx="21" cy="15" r="9"/><circle cx="116" cy="15" r="9"/></g>
<rect x="9" y="38" width="120" height="8" rx="3" fill="url(#steel)"/>
<rect x="15" y="57" width="108" height="55" rx="3" fill="#09142c"/>
<path d="M25 74h88M25 85h88M25 96h88" stroke="#495671" stroke-width="2"/>
<path d="M15 57h57L25 112H15zm72 0h12l-47 55H40z" fill="#cfe4ff" opacity=".12"/>
<path d="M0 124h138" stroke="#aabacb" stroke-width="6"/>'''

_MODELS = {
    'refrigerator': ('-64 -12 280 288', _FRIDGE),
    'washing_machine': ('-25 -9 210 210', _WASHER),
    'dishwasher': ('-25 -9 210 210', _DISHWASHER),
    'oven': ('-18 -32 200 200', _OVEN),
    'cooker': ('-24 -25 210 210', '<path d="M5 0v-9h55v9m14 0v-9h55v9" fill="#192940"/>'
               '<rect y="120" width="137" height="42" rx="3" fill="url(#steel)"/>' + _OVEN),
}
_GENERIC = ('-25 -9 210 210', '<rect x="19" width="122" height="162" rx="6" fill="url(#steel)"/>'
            '<rect x="19" y="14" width="122" height="8" fill="#192940"/>')


@lru_cache(maxsize=None)
def illustration(category):
    view, appliance = _MODELS.get(category) or _GENERIC
    return vector(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}">'
                  f'{_MATERIALS}{appliance}</svg>', 'appliance')
