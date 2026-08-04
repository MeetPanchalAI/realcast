"""realcast — a daily nowcast of real GDP per capita for the 40 largest economies.

The rule everything obeys:

    nominal LCU -> / population -> / CPI -> deseasonalise -> harmonise
                                                                |
                                                    only then, for display: USD/PPP

Four channels, all reduced to the same basis before any of them are combined:
quarterly nominal GDP, an annual national-accounts anchor, dated household survey
income, and official monthly wages. Each is divided by the *same* CPI at the
*same* base in the *same* local currency — an identity `realcast.guards` asserts
rather than assumes, because two series deflated by different price indices stay
plausible and quietly stop meaning the same thing.
"""

__version__ = "0.1.0"
