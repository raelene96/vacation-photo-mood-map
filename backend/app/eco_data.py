"""Starter list for the sustainable section. The admin can add to it or delete from it.

Checked December 2026. Building materials come from regional primers; fare-free transit
comes from https://en.wikipedia.org/wiki/Free_public_transport.
"""

TRANSIT = "https://en.wikipedia.org/wiki/Free_public_transport"
STRAW = "https://modelofarchitecture.org/sites/default/files/multiple-file/2026-04/2604_BBMC_Primer_Final.pdf"
EARTH = "https://www.huduser.gov/Publications/pdf/SouthwestHousing/SHT_ch3.pdf"
NORTHEAST = "https://www.youarethecity.com/wp-content/uploads/2025/11/Northeast-Atlas-for-Regenerative-Construction.pdf"
NORTHEAST_STATES = ["CT", "MA", "ME", "NH", "NJ", "NY", "PA", "RI", "VT"]

# kind, states (empty means the whole U.S.), name, detail, address
ECO = [
    ("material", ["ND", "SD", "KS", "NE", "MT", "WA", "OR", "ID", "CA"], "Straw", "A leftover from grain farming, used in straw-bale walls and panels.", STRAW),
    ("material", ["AZ", "NM", "TX", "CA"], "Adobe and rammed earth", "Local soil walls that stay cool in dry, sunny climates.", EARTH),
    ("material", NORTHEAST_STATES, "Hemp and local timber", "Regional plant-based insulation and framing.", NORTHEAST),
    ("material", [], "Reclaimed wood and fixtures", "Habitat ReStores sell donated building materials at low prices.", "https://www.habitat.org/restores"),
    ("service", [], "Buy Nothing groups", "Give and receive things for free with neighbours.", "https://buynothingproject.org/"),
    ("service", [], "Freecycle", "Pass on or pick up used items for free.", "https://www.freecycle.org/"),
    ("service", [], "Recycling search", "Find out where to recycle almost anything near you.", "https://search.earth911.com/"),
    ("service", [], "Weatherization help", "Free home energy upgrades for households that qualify.", "https://www.energy.gov/scep/wap/weatherization-assistance-program"),
    ("service", [], "211", "Free local help with food, bills and transport. You can also dial 211.", "https://www.211.org/"),
    ("service", [], "Free repair guides", "Step-by-step guides that keep things out of landfill.", "https://www.ifixit.com/"),
    ("service", [], "Energy rebates", "Rebates on efficient appliances by ZIP code.", "https://www.energystar.gov/rebate-finder"),
] + [
    ("transit", [state], name, detail, TRANSIT)
    for state, name, detail in [
        ("AZ", "Tucson: Sun Tran", "Buses and the streetcar are fare-free."),
        ("CA", "Commerce, Clovis and Irvine", "Local city buses are fare-free."),
        ("CO", "Breckenridge and Fort Collins", "Local buses are fare-free."),
        ("FL", "Tampa streetcar and Vero Beach buses", "Fare-free."),
        ("GA", "Athens buses", "Fare-free."),
        ("HI", "Hawaiʻi Island: Hele-On", "County buses are fare-free."),
        ("IA", "Iowa City buses", "Fare-free."),
        ("IL", "Macomb: Go West", "Fare-free."),
        ("IN", "Marion and Terre Haute buses", "Fare-free."),
        ("KS", "Lawrence buses", "Fare-free."),
        ("MA", "Worcester and Cape Cod", "Regional buses are fare-free."),
        ("MD", "Montgomery County: Ride On", "Fare-free."),
        ("MI", "Detroit QLine and People Mover", "Fare-free."),
        ("MO", "Columbia buses and the Kansas City streetcar", "Fare-free. Kansas City buses charge again since June 2026."),
        ("MT", "Missoula: Mountain Line", "Fare-free."),
        ("NC", "Chapel Hill and Boone buses", "Fare-free."),
        ("NM", "Albuquerque and Las Cruces buses", "Fare-free."),
        ("NY", "Staten Island Ferry and Q70 bus", "Fare-free."),
        ("OK", "Norman buses", "Fare-free."),
        ("OR", "Corvallis buses", "Fare-free."),
        ("SC", "Clemson area buses", "Fare-free."),
        ("TN", "Memphis buses", "Listed as fare-free."),
        ("UT", "Park City and Cache Valley buses", "Fare-free."),
        ("VA", "Richmond, Alexandria DASH and Fairfax CUE", "Fare-free."),
        ("WA", "Olympia, and Island, Jefferson, Mason, Clallam and Grant counties", "Local buses are fare-free."),
        ("WI", "Milwaukee: The Hop", "The streetcar is fare-free."),
    ]
]

# Dates are the usual federal ones. When one falls on a weekend or holiday it moves to the next business day.
TODOS = [
    ("Collect W-2s and 1099s", "By January 31"),
    ("File your federal tax return, or ask for an extension", "April 15"),
    ("Add to an IRA or HSA for last year", "April 15"),
    ("File your state tax return, if your state has one", "Usually April 15"),
    ("Pay estimated taxes, if you're self-employed", "April 15, June 15, September 15, January 15"),
    ("File your return if you had an extension", "October 15"),
    ("Check your tax withholding (W-4)", "Once a year"),
    ("Get your free credit reports", "Once a year"),
    ("Choose health insurance during open enrollment", "Starts November 1"),
    ("Use up your FSA balance", "Usually December 31"),
    ("Review insurance, beneficiaries and your budget", "Once a year"),
]
