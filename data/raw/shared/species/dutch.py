"""Resolve a Dutch tree name to an accepted binomial.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.

Almelo publishes its register with Dutch names and no scientific ones (250
distinct values over 38k trees); every other Dutch city publishes both.  This
is `shared.species.czech` for a fifth language: a curated dict, a key
normaliser, and a lookup that returns `None` rather than guessing.

    species_from_dutch_name("Zomereik")        # ('Quercus robur', None)
    species_from_dutch_name("Koningslinde")    # ('Tilia x europaea', 'Pallida')
    species_from_dutch_name("Linde")           # ('Tilia', None) -- a genus is an answer
    species_from_dutch_name("Onzinboom")       # (None, None)

**How it was curated.**  Each name was read against the Dutch/Latin column
pairs of the six registers that carry both (Deventer, Emmen, Ridderkerk,
Hilversum, Zwolle, Oss; December 2026, some 380,000 rows), which settle what a
Dutch council means by a name.  The sixty-odd names none of them uses are the
standard nursery names.  Where those registers spread one name over several
species (`Linde`, `Iep`, `Sierkers`, `Lijsterbes`), the genus is published.

**A name that is a cultivar resolves to both.**  `Kogelrobinia` is *Robinia
pseudoacacia* 'Umbraculifera' and nothing else.  A name for a habit or leaf
colour several cultivars share (`Zuilbeuk`, the columnar beeches; `Bruine
beuk`, the copper ones) resolves to the species alone.

Judgement calls:

* `Es`, `Beuk`, `Hulst` and `Hazelaar` are the native species, which the
  Dutch species register names by the bare word.  `Els`, `Iep`, `Linde`,
  `Meidoorn`, `Lijsterbes`, `Magnolia` and `Kornoelje` have no such default.
* `Grootbladige els` is *Alnus x spaethii* on all 767 rows that pair it.
* `Japanse sierkers` is *Prunus serrulata*, though one register also files
  *P. sargentii* under it: Almelo lists `Sargentkers` apart.
* `Venijnboom` is *Taxus baccata*; `Mammoetboom` *Sequoiadendron giganteum*.
* `Chinese treurwilg` is *Salix babylonica*, `Gele treurwilg` the hybrid
  *S. x sepulcralis* 'Chrysocoma'.
"""

from __future__ import annotations

import re
import unicodedata

_NOT_A_WORD_CHAR = re.compile(r"[^a-z0-9]+")


def dutch_name_key(value: str | None) -> str:
    """Case, diacritics, hyphens and spacing folded: `Pluim-es ` -> `pluim es`."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return _NOT_A_WORD_CHAR.sub(" ", text.casefold()).strip()


# A value is a species, or (species, cultivar).
DUTCH_SPECIES: dict[str, str | tuple[str, str]] = {
    # Acer -- esdoorn
    "gewone esdoorn": "Acer pseudoplatanus",
    "noorse esdoorn": "Acer platanoides",
    "noorse bolesdoorn": ("Acer platanoides", "Globosum"),
    "roodbladige noorse esdoorn": "Acer platanoides",
    "gevlekte noorse esdoorn": ("Acer platanoides", "Drummondii"),
    "spaanse aak": "Acer campestre",
    "rode esdoorn": "Acer rubrum",
    "zuilvormige rode esdoorn": "Acer rubrum",
    "freemansesdoorn": "Acer x freemanii",
    "witte esdoorn": "Acer saccharinum",
    "suikeresdoorn": "Acer saccharum",
    "colchische esdoorn": "Acer cappadocicum",
    "vederesdoorn": "Acer negundo",
    "amoer esdoorn": "Acer tataricum",
    "cissusbladige esdoorn": "Acer cissifolium",
    "grijze streepjesbast esdoorn": "Acer rufinerve",
    "pennsylvanische esdoorn": "Acer pensylvanicum",
    "japanse esdoorn": "Acer palmatum",
    "papieresdoorn": "Acer griseum",
    "zoeschen esdoorn": "Acer x zoeschense",
    # A leaf colour and a habit several Acer species share.
    "roodbladige esdoorn": "Acer",
    "zuil esdoorn": "Acer",
    # Aesculus -- paardenkastanje
    "witte paardenkastanje": "Aesculus hippocastanum",
    "zuilvormige paardenkastanje": "Aesculus hippocastanum",
    "rode paardenkastanje": "Aesculus x carnea",
    "gele pavia": "Aesculus flava",
    "rode pavia": "Aesculus pavia",
    "carolina paardenkastanje": "Aesculus",
    # Alnus -- els
    "els": "Alnus",
    "zwarte els": "Alnus glutinosa",
    "witte els": "Alnus incana",
    "hartbladige els": "Alnus cordata",
    "grootbladige els": "Alnus x spaethii",
    "rode els": "Alnus rubra",
    # Cut-leaved and golden forms exist of both native alders.
    "ingesneden els": "Alnus",
    "goud els": "Alnus",
    # Amelanchier -- krentenboompje
    "krentenboompje": "Amelanchier",
    "amerikaans krentenboompje": "Amelanchier lamarckii",
    # Betula -- berk
    "ruwe berk": "Betula pendula",
    "treurberk": "Betula pendula",
    "zuilberk": "Betula pendula",
    "varenberk": "Betula pendula",
    "zweedse berk": ("Betula pendula", "Dalecarlica"),
    "zachte berk": "Betula pubescens",
    "zwarte berk": "Betula nigra",
    "papierberk": "Betula papyrifera",
    "himalaya berk": "Betula utilis",
    "witte himalaya berk": "Betula utilis",
    "chinese berk": "Betula albosinensis",
    # Carpinus, Ostrya -- haagbeuk, hopbeuk
    "haagbeuk": "Carpinus betulus",
    "zuil haagbeuk": ("Carpinus betulus", "Fastigiata"),
    "eikbladige haagbeuk": ("Carpinus betulus", "Quercifolia"),
    "europese hopbeuk": "Ostrya carpinifolia",
    # Catalpa -- trompetboom
    "trompetboom": "Catalpa bignonioides",
    "bol trompetboom": ("Catalpa bignonioides", "Nana"),
    "grootbloemige trompetboom": "Catalpa speciosa",
    "gele trompetboom": "Catalpa ovata",
    # Cornus, Corylus
    "kornoelje": "Cornus",
    "gele kornoelje": "Cornus mas",
    "reuzenkornoelje": "Cornus controversa",
    "oost amerikaanse kornoelje": "Cornus florida",
    "hazelaar": "Corylus avellana",
    "boomhazelaar": "Corylus colurna",
    # Crataegus, Mespilus -- meidoorn, mispel
    "meidoorn": "Crataegus",
    "zuilvormige meidoorn": ("Crataegus monogyna", "Stricta"),
    "eenstijlige meidoorn": "Crataegus monogyna",
    "tweestijlige meidoorn": "Crataegus laevigata",
    "rode meidoorn": "Crataegus laevigata",
    "pruimbladige meidoorn": "Crataegus persimilis",
    "basterd hanenspoordoorn": "Crataegus x lavalleei",
    "mispel": "Mespilus germanica",
    # Fagus, Nothofagus -- beuk
    "beuk": "Fagus sylvatica",
    "rode beuk": "Fagus sylvatica",
    "bruine beuk": "Fagus sylvatica",
    "zuilbeuk": "Fagus sylvatica",
    "rode zuilbeuk": "Fagus sylvatica",
    "groene treurbeuk": ("Fagus sylvatica", "Pendula"),
    "bruine treurbeuk": ("Fagus sylvatica", "Purpurea Pendula"),
    "bonte rode beuk": "Fagus sylvatica",
    "varenbeuk": ("Fagus sylvatica", "Asplenifolia"),
    "rondbladige beuk": ("Fagus sylvatica", "Rotundifolia"),
    "antarctische schijnbeuk": "Nothofagus antarctica",
    # Fraxinus -- es
    "es": "Fraxinus excelsior",
    "bol es": ("Fraxinus excelsior", "Nana"),
    "eenbladige es": ("Fraxinus excelsior", "Diversifolia"),
    "goudes": ("Fraxinus excelsior", "Jaspidea"),
    "treures": ("Fraxinus excelsior", "Pendula"),
    "smalbladige es": "Fraxinus angustifolia",
    "pluim es": "Fraxinus ornus",
    "amerikaanse es": "Fraxinus americana",
    "zachte es": "Fraxinus pennsylvanica",
    "afgaanse es": "Fraxinus xanthoxyloides",
    # Gleditsia and the other legumes
    "valse christusdoorn": "Gleditsia triacanthos",
    "doornloze christusdoorn": "Gleditsia triacanthos",
    "doodsbeenderenboom": "Gymnocladus dioicus",
    "robinia": "Robinia pseudoacacia",
    "kogelrobinia": ("Robinia pseudoacacia", "Umbraculifera"),
    "japanse honingboom": "Styphnolobium japonicum",
    "amerikaans geelhout": "Cladrastis kentukea",
    "europese judasboom": "Cercis siliquastrum",
    "perzische slaapboom": "Albizia julibrissin",
    "goudenregen": "Laburnum",
    "basterd goudenregen": "Laburnum x watereri",
    # Juglandaceae
    "gewone walnoot": "Juglans regia",
    "zwarte walnoot": "Juglans nigra",
    "gewone vleugelnoot": "Pterocarya fraxinifolia",
    "pecannoot": "Carya illinoinensis",
    "witte bitternoot": "Carya tomentosa",
    # Magnoliaceae
    "magnolia": "Magnolia",
    "gewone magnolia": "Magnolia x soulangeana",
    "noordelijke japanse magnolia": "Magnolia kobus",
    "loebners magnolia": "Magnolia x loebneri",
    "bosmagnolia": "Magnolia acuminata",
    "zuidelijke magnolia": "Magnolia grandiflora",
    "groenblijvende magnolia": "Magnolia grandiflora",
    "amerikaanse tulpenboom": "Liriodendron tulipifera",
    "zuilvormige tulpenboom": ("Liriodendron tulipifera", "Fastigiatum"),
    # Malus, Pyrus -- appel, peer
    "appel": "Malus",
    "sierappel": "Malus",
    "kersappel": "Malus baccata",
    "treur kersappel": "Malus baccata",
    "wilde appel": "Malus sylvestris",
    "eetappel": "Malus domestica",
    "peer": "Pyrus",
    "sierpeer": "Pyrus calleryana",
    "callerypeer": "Pyrus calleryana",
    "stoofpeer": "Pyrus communis",
    # Platanus -- plataan
    "gewone plataan": "Platanus x hispanica",
    "zuilvormige gewone plataan": "Platanus x hispanica",
    "oosterse plataan": "Platanus orientalis",
    # Populus -- populier, abeel
    "zwarte populier": "Populus nigra",
    "italiaanse populier": ("Populus nigra", "Italica"),
    "canadese populier": "Populus x canadensis",
    "ratelpopulier": "Populus tremula",
    "witte balsempopulier": "Populus trichocarpa",
    "zuilvormige chinese populier": ("Populus simonii", "Fastigiata"),
    "witte abeel": "Populus alba",
    "zuilvormige witte abeel": "Populus alba",
    "grauwe abeel": "Populus x canescens",
    # Prunus -- kers, pruim
    "prunus": "Prunus",
    "bolprunus": "Prunus",
    "sierkers": "Prunus",
    "zoete kers": "Prunus avium",
    "japanse sierkers": "Prunus serrulata",
    "japanse treursierkers": "Prunus",
    "sargentkers": "Prunus sargentii",
    "tibetkers": "Prunus serrula",
    "goundouin kers": "Prunus x gondouinii",
    "schmittskers": "Prunus x schmittii",
    "vogelkers": "Prunus padus",
    "amerikaanse vogelkers": "Prunus serotina",
    "weichselboom": "Prunus mahaleb",
    "kerspruim": "Prunus cerasifera",
    "pruim": "Prunus domestica",
    # Quercus, Castanea -- eik
    "zomereik": "Quercus robur",
    "zuileik": ("Quercus robur", "Fastigiata"),
    "wintereik": "Quercus petraea",
    "moeraseik": "Quercus palustris",
    "amerikaanse eik": "Quercus rubra",
    "moseik": "Quercus cerris",
    "hongaarse eik": "Quercus frainetto",
    "scharlakeneik": "Quercus coccinea",
    "wilgbladige eik": "Quercus phellos",
    "steeneik": "Quercus ilex",
    "kastanjebladige eik": "Quercus castaneifolia",
    "tamme kastanje": "Castanea sativa",
    # Salix -- wilg
    "schietwilg": "Salix alba",
    "koraalwilg": "Salix alba",
    "gele treurwilg": ("Salix x sepulcralis", "Chrysocoma"),
    "chinese treurwilg": "Salix babylonica",
    "krulwilg": "Salix babylonica",
    "boswilg": "Salix caprea",
    "laurierwilg": "Salix pentandra",
    # Sorbus -- lijsterbes, meelbes
    "lijsterbes": "Sorbus",
    "wilde lijsterbes": "Sorbus aucuparia",
    "tamme lijsterbes": "Sorbus domestica",
    "amerikaanse lijsterbes": "Sorbus americana",
    "elsbladige lijsterbes": "Sorbus alnifolia",
    "arnold lijsterbes": "Sorbus x arnoldiana",
    "meelbes": "Sorbus aria",
    "zweedse meelbes": "Sorbus intermedia",
    "breedbladige meelbes": "Sorbus latifolia",
    "gedeelde meelbes": "Sorbus x thuringiaca",
    "devon meelbes": "Sorbus devoniensis",
    "elsbes": "Sorbus torminalis",
    # Tilia -- linde
    "linde": "Tilia",
    "winterlinde": "Tilia cordata",
    "zomerlinde": "Tilia platyphyllos",
    "hollandse linde": "Tilia x europaea",
    "koningslinde": ("Tilia x europaea", "Pallida"),
    "zilverlinde": "Tilia tomentosa",
    "krimlinde": "Tilia x euchlora",
    "mongoolse linde": "Tilia mongolica",
    "mantsjoerijse linde": "Tilia mandshurica",
    "amerikaanse linde": "Tilia americana",
    # Ulmus, Zelkova, Celtis -- iep
    "iep": "Ulmus",
    "zuil iep": "Ulmus",
    "prieel iep": ("Ulmus", "Camperdownii"),
    "goudiep": ("Ulmus x hollandica", "Wredei"),
    "hollandse iep": "Ulmus x hollandica",
    "huntingdons iep": ("Ulmus x hollandica", "Vegeta"),
    "monumentaal iep": ("Ulmus minor", "Sarniensis"),
    "lobel iep": ("Ulmus", "Lobel"),
    "ruwe iep": "Ulmus glabra",
    "fladderiep": "Ulmus laevis",
    "japanse zelkova": "Zelkova serrata",
    "oosterse netelboom": "Celtis australis",
    # Other broadleaves
    "amerikaanse amberboom": "Liquidambar styraciflua",
    "zuil amberboom": "Liquidambar styraciflua",
    "perzisch ijzerhout": "Parrotia persica",
    "katsuraboom": "Cercidiphyllum japonicum",
    "hemelboom": "Ailanthus altissima",
    "hulst": "Ilex aquifolium",
    "gewone vlier": "Sambucus nigra",
    "bijenboom": "Tetradium daniellii",
    "vaantjesboom": "Davidia involucrata",
    "fluweelboom": "Rhus typhina",
    "zwarte tupeloboom": "Nyssa sylvatica",
    "gele zeepboom": "Koelreuteria paniculata",
    "witte moerbei": "Morus alba",
    "sneeuwklokjesboom": "Halesia carolina",
    # Ginkgo and the conifers
    "japanse notenboom": "Ginkgo biloba",
    "zuilvormige japanse notenboom": "Ginkgo biloba",
    "grove den": "Pinus sylvestris",
    "zwarte den": "Pinus nigra",
    "oostenrijkse den": "Pinus nigra",
    "weymouthden": "Pinus strobus",
    "douglasspar": "Pseudotsuga menziesii",
    "fijnspar": "Picea abies",
    "servische spar": "Picea omorika",
    "sitkaspar": "Picea sitchensis",
    "blauwe spar": "Picea pungens",
    "nordmannspar": "Abies nordmanniana",
    "canadese hemlockspar": "Tsuga canadensis",
    "westelijke hemlockspar": "Tsuga heterophylla",
    "europese lariks": "Larix decidua",
    "japanse lariks": "Larix kaempferi",
    "libanonceder": "Cedrus libani",
    "venijnboom": "Taxus baccata",
    "ierse taxus": ("Taxus baccata", "Fastigiata"),
    "watercipres": "Metasequoia glyptostroboides",
    "moerascipres": "Taxodium distichum",
    "sikkelcipres": "Cryptomeria japonica",
    "californische cipres": "Chamaecyparis lawsoniana",
    "nootkacipres": "Chamaecyparis nootkatensis",
    "treur nootkacipres": ("Chamaecyparis nootkatensis", "Pendula"),
    "mammoetboom": "Sequoiadendron giganteum",
    "levensboom": "Thuja",
    "westerse levensboom": "Thuja occidentalis",
    "reuzenlevensboom": "Thuja plicata",
}


def species_from_dutch_name(value: str | None) -> tuple[str | None, str | None]:
    """`(species, cultivar)` for a Dutch name, or `(None, None)` when unresolved.

    An unresolved value is never passed through: a capitalised Dutch word is
    indistinguishable from a genus to `sanitize_species` and would publish as
    an invented one.
    """
    resolved = DUTCH_SPECIES.get(dutch_name_key(value))
    if resolved is None:
        return None, None
    return resolved if isinstance(resolved, tuple) else (resolved, None)
