"""Wi-Fi country override list (Settings & status > Wi-Fi > Advanced > Wi-Fi country): ISO 3166-1 alpha-2 code,
English name, Spanish name. Optional: the country is normally learned automatically."""
COUNTRIES = (
    ("AR", "Argentina", "Argentina"), ("AU", "Australia", "Australia"), ("AT", "Austria", "Austria"),
    ("BE", "Belgium", "Bélgica"), ("BO", "Bolivia", "Bolivia"), ("BR", "Brazil", "Brasil"),
    ("BG", "Bulgaria", "Bulgaria"), ("CA", "Canada", "Canadá"), ("CL", "Chile", "Chile"), ("CN", "China", "China"),
    ("CO", "Colombia", "Colombia"), ("CR", "Costa Rica", "Costa Rica"), ("HR", "Croatia", "Croacia"),
    ("CU", "Cuba", "Cuba"), ("CY", "Cyprus", "Chipre"), ("CZ", "Czechia", "Chequia"), ("DK", "Denmark", "Dinamarca"),
    ("DO", "Dominican Republic", "República Dominicana"), ("EC", "Ecuador", "Ecuador"), ("EG", "Egypt", "Egipto"),
    ("SV", "El Salvador", "El Salvador"), ("EE", "Estonia", "Estonia"), ("FI", "Finland", "Finlandia"),
    ("FR", "France", "Francia"), ("DE", "Germany", "Alemania"), ("GR", "Greece", "Grecia"),
    ("GT", "Guatemala", "Guatemala"), ("HN", "Honduras", "Honduras"), ("HK", "Hong Kong", "Hong Kong"),
    ("HU", "Hungary", "Hungría"), ("IS", "Iceland", "Islandia"), ("IN", "India", "India"),
    ("ID", "Indonesia", "Indonesia"), ("IE", "Ireland", "Irlanda"), ("IL", "Israel", "Israel"),
    ("IT", "Italy", "Italia"), ("JP", "Japan", "Japón"), ("KR", "South Korea", "Corea del Sur"),
    ("LV", "Latvia", "Letonia"), ("LT", "Lithuania", "Lituania"), ("LU", "Luxembourg", "Luxemburgo"),
    ("MY", "Malaysia", "Malasia"), ("MT", "Malta", "Malta"), ("MX", "Mexico", "México"),
    ("MA", "Morocco", "Marruecos"), ("NL", "Netherlands", "Países Bajos"), ("NZ", "New Zealand", "Nueva Zelanda"),
    ("NI", "Nicaragua", "Nicaragua"), ("NO", "Norway", "Noruega"), ("PA", "Panama", "Panamá"),
    ("PY", "Paraguay", "Paraguay"), ("PE", "Peru", "Perú"), ("PH", "Philippines", "Filipinas"),
    ("PL", "Poland", "Polonia"), ("PT", "Portugal", "Portugal"), ("PR", "Puerto Rico", "Puerto Rico"),
    ("RO", "Romania", "Rumanía"), ("SA", "Saudi Arabia", "Arabia Saudí"), ("SG", "Singapore", "Singapur"),
    ("SK", "Slovakia", "Eslovaquia"), ("SI", "Slovenia", "Eslovenia"), ("ZA", "South Africa", "Sudáfrica"),
    ("ES", "Spain", "España"), ("SE", "Sweden", "Suecia"), ("CH", "Switzerland", "Suiza"),
    ("TW", "Taiwan", "Taiwán"), ("TH", "Thailand", "Tailandia"), ("TR", "Türkiye", "Turquía"),
    ("UA", "Ukraine", "Ucrania"), ("AE", "United Arab Emirates", "Emiratos Árabes Unidos"),
    ("GB", "United Kingdom", "Reino Unido"), ("US", "United States", "Estados Unidos"),
    ("UY", "Uruguay", "Uruguay"), ("VE", "Venezuela", "Venezuela"), ("VN", "Vietnam", "Vietnam"),
)


def name(code, lang):
    for c, en, es in COUNTRIES:
        if c == code:
            return es if lang == "es" else en
    return code


def sorted_for(lang):
    """v0.8.4: the same static list in the same order everywhere (ISO code), whatever the language."""
    return sorted(COUNTRIES, key=lambda c: c[0])
