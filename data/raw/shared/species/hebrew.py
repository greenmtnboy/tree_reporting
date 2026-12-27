"""Resolve an Israeli tree survey's Hebrew name to an accepted binomial.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.

Tel Aviv's 2016-17 surveys and Hod HaSharon's 2023 survey name their trees in
Hebrew (`פיקוס השדרות`, `סיגלון עלה מימוסה`); Tel Aviv gives a binomial too on
2,432 of its rows, which is what the disputed names below were checked
against, and Hod HaSharon on none.  Typed by hand over some seventeen thousand
rows each, one tree appears under many spellings: *Brachychiton acerifolius*
is `ברכיטון אדרי`, `ברכיכיטון אדרי`, `ברכיכטון אדרי`.

So the lookup has two steps, unlike its siblings':

1. **the whole name**, reduced by `hebrew_name_key`: anything in parentheses
   and everything that is not a Hebrew letter goes, and a doubled ו or י is
   written once (`מייש` and `מיש`, `וושינגטוניה` and `ושינגטוניה`), since full
   and defective spelling is a typist's choice and never a different plant;
2. **the genus**, from the first word (`HEBREW_GENERA`).  A Hebrew plant name
   puts the genus first, so `קליסטמון קינגס פארק`, `אלון גדול עוקצים` and a
   misspelt epithet all stay the genus they state.  `דקל` is "palm" and
   resolves to the Palm sentinel.

`None` otherwise, which publishes as `Unknown`: `לא מזוהה` ("not
identified"), `עצי פרי נשירים` ("deciduous fruit trees"), and `דק פרי`,
`סהרון`, `צחר`, which could not be tied to one genus.

**Names worth a word.**  `שלטית מקומטת` is *Peltophorum dubium* in Tel Aviv's
own pairs, as is `שלטית מסופקת`.  `מילה ירוקת עד` is *Fraxinus uhdei* there.
`שיטה מכחילה` ("the bluish acacia") is *Acacia saligna*, 234 of 234.  `תויה`
stands for both *Thuja* and *Platycladus* in Israeli nurseries and stays
`Thuja` only as a genus; `תויה מזרחית` is *Platycladus orientalis*.

`tests/test_hebrew_species.py` pins the mechanical half; the taxonomy is
reviewed by reading the file.
"""

from __future__ import annotations

import re
import unicodedata

_PARENTHETICAL = re.compile(r"\([^)]*\)")
_NOT_HEBREW = re.compile(r"[^\u05d0-\u05ea]+")
_DOUBLED = re.compile(r"([\u05d5\u05d9])\1+")


def _words(value: str | None) -> list[str]:
    if value is None:
        return []
    text = _PARENTHETICAL.sub(" ", unicodedata.normalize("NFKC", str(value)))
    return [_DOUBLED.sub(r"\1", word) for word in _NOT_HEBREW.sub(" ", text).split()]


def hebrew_name_key(value: str | None) -> str:
    """A published Hebrew name reduced to the form the tables use."""
    return "".join(_words(value))


_SPECIES: dict[str, tuple[str, ...]] = {
    "Acacia salicina": ("שיטת עלי ערבה",),
    "Acacia saligna": ("שיטה מכחילה", "שיטה כחלחלה"),
    "Acer campestre": ("אדר מצוי",),
    "Acer obtusifolium": ("אדר סורי",),
    "Acer palmatum": ("אדר כפני",),
    "Ailanthus altissima": ("אילנטה בלוטית", "אילנתה בלוטית", "אילטה בלוטית"),
    "Albizia julibrissin": ("אלביציה ורודה",),
    "Albizia lebbeck": ("אלביציה צהובה", "אלבציה צהובה"),
    "Alectryon tomentosus": ("כרבל לביד", "קרבל לביד", "כבל לביד"),
    "Annona cherimola": ("אנונה תרבותית",),
    "Annona squamosa": ("אנונה קשקשית",),
    "Araucaria heterophylla": ("אראוקריה רמה", "ארוקאריה רמה", "ארוקריה רמה"),
    "Arbutus unedo": ("קטלב משונן",),
    "Archontophoenix alexandrae": ("ארכי תמר אלכסנדרה",),
    "Averrhoa carambola": ("קרמבולה",),
    "Bauhinia galpinii": ("בוהניה גלפינית",),
    "Bauhinia purpurea": ("בוהניה ארגמנית",),
    "Bauhinia tomentosa": ("בוהניה לבידה", "בוהיניה לבידה"),
    "Bauhinia variegata": ("בוהניה מגוונת", "בוהיניה מגוונת", "בוניניה מגוונת"),
    "Bismarckia nobilis": ("בסמרקיה אצילה", "דקל בסמרקיה"),
    "Bolusanthus speciosus": ("בלוסנתוס נאה", "בלוסנטוס נאה", "בולוסנתוס נאה", "בולסנתוס נאה"),
    "Bombax ceiba": (
        "בומבק צייבה", "בומבקס צייבה", "בומבק צבייה", "בומבק צביה", "בומבקס צבייה", "בומבקס הודי",
    ),
    "Brachychiton acerifolius": ("ברכיטון אדרי", "ברכיכיטון אדרי", "ברכיכטון אדרי"),
    "Brachychiton australis": ("ברכיטון אוסטרלי", "ברכיכיטון אוסטרלי", "ברכיכיטון אוסטראלי", "ברכיכטון אוסטרלי"),
    "Brachychiton discolor": ("ברכיטון דו גוני", "ברכיכיטון דו גוני", "ברכיכטון דו גוני", "ברכיטון דו ג'וני"),
    "Brachychiton populneus": (
        "ברכיטון צפצפתי", "ברכיכיטון צפצפתי", "ברכיכטון צפצפתי", "ברכיכ צפצפתי", "ברגיגיטון צפצפתי",
    ),
    "Brachychiton rupestris": (
        "ברכיטון הסלעים", "ברכיטון הסלע", "ברכיכיטון הסלעים", "ברכיכיטון הסלע", "ברכיכטון הסלעים",
    ),
    "Butia odorata": ("בוטיה דרומית",),
    "Melaleuca viminalis": (
        "קליסטמון הנצרים", "קליסטימון הנצרים", "קלייסטימון הנצרים",
    ),
    "Camphora officinarum": ("קינמון קמפרי", "קינמון קמפורי"),
    "Carica papaya": ("פפאיה", "פפיה מצויה"),
    "Carya illinoinensis": ("פקאן", "קריית הפקן", "קריית הפקאן"),
    "Cascabela thevetia": ("תבטיה הרדופית", "טבתיה הרדופית"),
    "Cassia fistula": ("כסיית האבוב", "כסיה אבובית", "כסיה האבוב", "כסייה בקבוקית"),
    "Casuarina equisetifolia": ("קזוארינה שבטבטית", "קוזהרינה שבתבתית"),
    "Catalpa bignonioides": ("קטלפה ביגנונית",),
    "Ceiba insignis": ("כורזיה בקבוקית", "כוריזיה בקבוקית"),
    "Ceiba speciosa": ("כורזיה הדורה", "כוריזיה הדורה"),
    "Celtis africana": ("מייש אפרקני",),
    "Celtis australis": ("מייש דרומי",),
    "Celtis bungeana": ("מייש בונגה",),
    "Celtis occidentalis": ("מיש מערבי",),
    "Celtis sinensis": ("מיש סיני",),
    "Ceratonia siliqua": ("חרוב מצוי", "חרוב"),
    "Cercis canadensis": ("כליל קנדי", "כליל החורש קנדי"),
    "Cercis siliquastrum": ("כליל החורש", "כליל החורש לבן"),
    "Chamaerops humilis": ("דקל שמרופס", "כמרופס נמוך"),
    "Citharexylum spinosum": ("קתרוסית מרובעת", "קטרוסית מרובעת", "קתרוסית מרועת", "קתרוסית"),
    "Citrus maxima": ("הדר הפומלו", "הדר הפומלה", "הדר פומלה"),
    "Citrus reticulata": ("הדר המנדרין", "הדר המנדרינה"),
    "Citrus x aurantium": ("הדר החושחש", "הדר חושחש", "חושחש"),
    "Citrus x limon": ("הדר הלימון", "הדר לימון", "הדר לימון יוריקה"),
    "Citrus x paradisi": ("הדר האשכולית", "הדר אשכולית"),
    "Citrus x sinensis": ("הדר התפוז", "הדר תפוז", "הדרי תפוז", "הדר הלתפוז"),
    "Citrus japonica": ("הדר הקומקווט", "הדר קומקווט", "הדר קונקווט", "קונקווט", "קוונקווט", "קוונקוט", "קומקוואט"),
    "Corymbia citriodora": ("אקליפטוס לימוני", "קורמביה לימוני", "קורימביה לימוני"),
    "Corymbia torelliana": (
        "קורמביה טורל", "קורימביה טורל", "אקליפטוס טוראל", "אקליפטוס טוראלי", "אקליפטוס טורלי",
        "איקליפטוס טורלי",
    ),
    "Cotinus coggygria": ("קוטינוס מזרחי",),
    "Cupaniopsis anacardioides": ("קופניון אנקרדי", "קופיניון אנקרדי", "קופן אנקרדי", "קופיון אנקרדי"),
    "Cupressus arizonica": ("ברוש אריזוני", "ברוש אריזוני קירח", "ברוש קירח", "ברוש מכסיף"),
    "Cupressus macrocarpa": ("ברוש גדול פירות", "ברוש גדול פירות לימוני", "ברוש לימוני"),
    "Cupressus sempervirens": (
        "ברוש מצוי", "ברוש מצוי אופקי", "ברוש מצוי צריפי", "ברוש צריפי", "ברוש טוטם",
    ),
    "Cycas revoluta": ("ציקס מופשל", "צייקס מופשל"),
    "Cycas thouarsii": ("ציקס טורסאי",),
    "Cydonia oblonga": ("חבוש", "חבוש מוארך"),
    "Dalbergia sissoo": ("סיסם הודי", "סיסים הודי", "סיסם הודי אמברלה", "סיסם"),
    "Delonix regia": ("צאלון נאה", "צאלון נאה בוגר", "צאלון"),
    "Diospyros kaki": ("אפרסמון",),
    "Diospyros virginiana": ("אפרסמון אמריקאי",),
    "Dypsis decaryi": (
        "דיפסיס דקארי", "דיפסיס משולש", "דקל משולש", "ניאודיפסיס דקריי", "דקל נאודיפסיס",
    ),
    "Enterolobium contortisiliquum": ("אנטרולוביום כפוף פרי",),
    "Enterolobium cyclocarpum": (
        "אנטרולוביום עגול פרי", "אנטיבוליום עגול פרי", "אנטבליום עגול פרי", "אנטיבליום עגול פרי",
    ),
    "Eriobotrya japonica": ("שסק יפני", "שסק"),
    "Erythrina falcata": ("אלמוגן חרמשי",),
    "Erythrina abyssinica": ("אלמוגן אתיופי",),
    "Erythrina variegata": ("אלמוגן הודי",),
    "Eucalyptus camaldulensis": ("איקליפטוס המקור", "אקליפטוס המקור"),
    "Eucalyptus gomphocephala": ("איקליפטוס מסמרי", "אקליפטוס מסמרי"),
    "Eucalyptus melanophloia": ("איקליפטוס שחור סות",),
    "Eucalyptus occidentalis": ("אקליפטוס מערבי",),
    "Eugenia uniflora": ("אוגניה חד פרחית", "פיטנגו", "פיתנגו"),
    "Euphorbia cotinifolia": ("חלבלוב דמוי קוטינוס",),
    "Euphorbia tirucalli": ("חלבלוב רותמי", "חבלבל רותמי"),
    "Feijoa sellowiana": ("פיג'ואה תרבותית", "פיג'ואה", "פג'ויה", "פיג'ויה"),
    "Ficus benghalensis": ("פיקוס בנגלי", "פיקוס בנגאלי"),
    "Ficus benjamina": ("פיקוס בנימינה", "פיקוס בנימניה", "פיקוס בינימינה", "פיקוס בנימנה", "פיקוס בנימינה מגוון"),
    "Ficus binnendykii": ("פיקוס צר עלים", "פיקוס ארוך עלים"),
    "Ficus carica": ("פיקוס התאנה", "פיקוס תאנה", "תאנה", "פיקוס הץאנה"),
    "Ficus elastica": ("פיקוס הגומי", "פיקוס גומי", "פיקוס הגומי מגוון"),
    "Ficus lyrata": ("פיקוס כינורי",),
    "Ficus microcarpa": (
        "פיקוס השדרות", "פיקוס השדרות מגוון", "פיקוס השדרת", "פחקוס השדרות", "פיקןס השדרות",
        "פיקוס גרין איילנד", "פיקוס גרין אילנד",
    ),
    "Ficus obliqua": ("פיקוס מעוקם", "פיקוס עקום"),
    "Ficus religiosa": ("פיקוס קדוש",),
    "Ficus rubiginosa": ("פיקוס חלוד",),
    "Ficus sycomorus": ("פיקוס השקמה", "שקמה"),
    "Fraxinus americana": ("מילה אמריקאית", "מילה אמריקנית", "מילה אמרקאית"),
    "Fraxinus angustifolia": ("מילה סורית",),
    "Fraxinus pennsylvanica": ("מילה פנסילוונית", "מילה פנסילבנית"),
    "Fraxinus uhdei": ("מילה ירוקת עד",),
    "Gleditsia triacanthos": ("גלדיציה תלת קוצית", "גלדיצייה תלת קוצית"),
    "Grevillea robusta": (
        "גרווילאה חסונה", "גרווליאה חסונה", "גרוילאה חסונה", "גרוויליאה חסונה", "גרויליאה חסונה",
        "גרווילאה חסונה בוגר",
    ),
    "Handroanthus impetiginosus": ("טבבויה איפה", "טבבויה אייפה", "טבוביה איפה", "אייפה"),
    "Harpephyllum caffrum": ("מיגלון אפרקאי", "מגלון אפרקני", "מגלון אפרקאי", "מגלן אפרקאי", "מגלון אפריקני"),
    "Hibiscus tiliaceus": (
        "היביסקוס סתריה", "היבסקוס סתריה", "הביסקוס סתריה", "היביסקוס סטירה", "היביסקוס סטריה",
        "הביסקוס סטריה", "היביסקוס סיתריה", "היבסקוס טלייתי סתריה", "היביסקוס טלייתי סתריה",
        "היבסקוס טלייתי", "היביסקוס טלייתי",
    ),
    "Hovenia dulcis": ("הובניה מתוקה",),
    "Inga vera": ("אינגה אמיתית",),
    "Jacaranda mimosifolia": (
        "סיגלון עלה מימוסה", "סיגלון עלי מימוסה", "סיגלון עלה מימוזה", "סיגלון על מימוזה",
        "סיגלון בונסאי בלו", "סיגלון", "סגלון", "ג'קרנדה סיגלון",
    ),
    "Jatropha integerrima": ("יתרופית תמימה",),
    "Juglans regia": ("אגוז המלך",),
    "Juniperus chinensis": ("ערער סיני משונץ",),
    "Kigelia africana": ("קיגליה מנוצה", "קיגלה מנוצה"),
    "Koelreuteria bipinnata": ("פנסית דו נוצתית", "קלוריוטריה דו נוצתית", "פנסית דן נוצתית"),
    "Lagerstroemia indica": (
        "לגוסטרמיה הודית", "לגרסטרמיה הודית", "לגסטרמיה הודית", "לגסטקמיה הודית",
    ),
    "Lagerstroemia speciosa": ("לגוסטרמיה גדולת פרחים",),
    "Lagunaria patersonia": (
        "לגונריית פטרסון", "לגונרית פטרסון", "ליגוונרית פיטרסון", "ליגוונרית פטרסון",
        "לגוונריות פיטרסון", "לגוונרית פטרסון",
    ),
    "Laurus nobilis": ("ער אציל",),
    "Ligustrum japonicum": ("ליגוסטרום יפני",),
    "Ligustrum lucidum": ("ליגוסטרום מבריק",),
    "Liquidambar styraciflua": ("ליקווידמבר לבני", "ליקווידמבר ליבני"),
    "Litchi chinensis": ("ליצ'י",),
    "Livistona chinensis": ("לווינסטוניה סינית",),
    "Macadamia tetraphylla": ("מקדמיה רבועה", "מקדמיה מרובעת"),
    "Macadamia ternifolia": ("מקדמיה משולשת",),
    "Magnolia grandiflora": ("מגנוליה גדולת פרחים", "מגנוליה גדלת פרחים", "מגנוגדולת פרחים", "מגנוליה גרנדיפלורה"),
    "Malus domestica": ("תפוח",),
    "Mangifera indica": ("מנגו", "מנגו הודי"),
    "Melaleuca lanceolata": ("מללויקה אזמלנית", "מלוליקה אזמלנית"),
    "Melia azedarach": ("אזדרכת מצויה", "אזדרכת", "אזדרת מצויה"),
    "Moringa oleifera": ("מורינגה מכונפת",),
    "Moringa peregrina": ("מורינגה רותמית", "מורינגה רותימית"),
    "Morus alba": ("תות לבן", "תות לבן נקבי", "תות לבן דולבני", "תות לבן בכותי", "תות בכות", "תות בכותי"),
    "Morus nigra": ("תות שחור",),
    "Myrtus communis": ("הדס מצוי",),
    "Nerium oleander": ("הרדוף הנחלים",),
    "Olea europaea": ("זית אירופי", "זית ארופאי", "זית ארופי", "זית מצוי", "זית"),
    "Pararchidendron pruinosum": ("פארארכידנדרון מעוקל",),
    "Parkinsonia aculeata": ("פרקינסוניה שיכנית",),
    "Peltophorum dubium": (
        "שלטית מקומטת", "שלטית מסופקת", "שלטיץ מקומטת", "פאלתפורום דביום", "פלתפורום דביום",
        "פלטופורום דוביום", "פלטפורום דביום", "פאלתפורום דיביום", "פלטופרום דביום",
    ),
    "Persea americana": ("אבוקדו", "אבוקדו אמריקני", "אבוקדו מינים שונים"),
    "Phoenix canariensis": ("תמר קנרי", "דקל קנארי", "דקל קנרי"),
    "Phoenix dactylifera": ("תמר מצוי", "דקל תמר"),
    "Phoenix reclinata": ("תמר נטוי",),
    "Phoenix roebelenii": ("דקל רובליני", "דקל רובוליני", "רובליני", "תמר רובליני"),
    "Phoenix rupicola": ("תמר הסלעים",),
    "Phytolacca dioica": ("פיטולקה דו ביתית", "פיטולוקה דו ביתית"),
    "Pinus brutia": ("אורן קפרסאי", "אורן קפריסאי"),
    "Pinus canariensis": ("אורן קנרי", "אורן קנארי"),
    "Pinus halepensis": ("אורן ירושלים",),
    "Pinus pinea": ("אורן הגלעין", "אורן הסלע"),
    "Pistacia atlantica": ("אלה אטלנטית",),
    "Pistacia chinensis": ("אלה סינית",),
    "Pistacia lentiscus": ("אלת המסטיק",),
    "Pistacia palaestina": ("אלה ארץ ישראלית",),
    "Pittosporum undulatum": ("פיטוספורום גלוני",),
    "Platanus mexicana": ("דולב מקסיקני", "דולב מכסיקני"),
    "Platanus orientalis": ("דולב מזרחי", "דולב מיזרחי"),
    "Platanus racemosa": ("דולב קליפורני",),
    "Platanus x hispanica": ("דולב אדרי",),
    "Platycladus orientalis": ("תויה מזרחית", "תוויה מזרחית"),
    "Plumeria rubra": ("פלומריה ריחנית", "פלומאיה ריחנית"),
    "Populus alba": ("צפצפה מכסיפה",),
    "Populus deltoides": ("צפצפה מקוצעת",),
    "Populus nigra": ("צפצפה שחורה",),
    "Neltuma alba": ("ינבוט לבן",),
    "Prunus armeniaca": ("משמש", "מישמש"),
    "Prunus cerasifera": ("שזיף פיסארדי", "שזיף פסרדי", "שזיף פיסרדי", "שזיף פקרדי", "שיזף פסארדי", "שיזף פסרדי", "שיזף פיסנדרי", "פיסרדי"),
    "Prunus dulcis": ("שקד מצוי", "שקד", "שקדיה"),
    "Prunus persica": ("אפרסק", "אפרסק מצוי", "נקטרינה"),
    "Psidium cattleyanum": ("גואיבה תותית", "גויאבה תותית"),
    "Psidium guajava": ("גויאבה מצויה", "גואיבה מצויה", "גויאבה", "גוויאבה", "גוויאוה", "גויאווה", "גוייאוה", "גוייאבה", "גואיבה"),
    "Punica granatum": ("רימון מצוי", "רימון", "ריצון מצוי", "רימום מצוי"),
    "Pyrus calleryana": ("אגס קלרי", "אגס קלארי"),
    "Pyrus communis": ("אגס תרבותי",),
    "Quercus calliprinos": ("אלון מצוי",),
    "Quercus infectoria": ("אלון תולע",),
    "Quercus ithaburensis": ("אלון התבור", "אלון תבור"),
    "Quercus robur": ("אלון אנגלי",),
    "Quercus suber": ("אלון השעם",),
    "Quercus virginiana": ("אלון וירג'יניאני",),
    "Rhamnus alaternus": ("אשחר רחב עלים",),
    "Robinia pseudoacacia": ("רובינה בת שיטה", "רוביניה בת שיטה", "רובניה בת שיטה"),
    "Roystonea regia": ("רויסטוניאה מלכותית",),
    "Sabal palmetto": ("סבל פלמטו",),
    "Salix acutifolia": ("ערבה מחודדת",),
    "Salix babylonica": ("ערבה בוכיה", "ערבה בוכייה"),
    "Sambucus nigra": ("סמבוק שחור",),
    "Schefflera actinophylla": ("שפלרה מקרינה", "שיפלרה מקרינה", "שפלירה מקרינה", "ברסאיה מקרינה"),
    "Schinus terebinthifolia": ("פלפילון דמוי אלה", "פלפלון דמוי אלה", "פילפילון דמוי אלה", "פילפלון דמוי אלה"),
    "Senna spectabilis": ("כסיה נאה",),
    "Spathodea campanulata": ("מתחלית פעמונית", "מתחילית פעמונית", "מתכלית פעמונית", "מתחלית פאמונית", "ספטודאה מתחלית פעמונית", "מתחלית פאמונית ספטודאה"),
    "Strelitzia nicolai": ("סטרלצית ניקולאי",),
    "Styphnolobium japonicum": ("סופורה יפנית", "סיפורה יפנית", "ספורה יפנית"),
    "Syagrus romanzoffiana": ("סייגרוס רומנזוף", "סיאגרוס רומנזוף", "סייגרוס רומנסוף", "סייגרוס רומנוף", "דקל קוקוס"),
    "Syzygium jambos": ("סיזיגיון ימבוס", "תפוח הורד"),
    "Syzygium smithii": ("אקמנה סמיטי",),
    "Tamarindus indica": ("תמרינד הודי", "תמרינד"),
    "Tamarix aphylla": ("אשל הפרקים",),
    "Tamarix chinensis": ("אשל סיני",),
    "Taxodium distichum": ("טוקסידיום דו טורי", "טכסודיון דו טורי", "טוכסדיון דו טורי", "טוקסודיום דו טורי"),
    "Tipuana tipu": ("מכנף נאה",),
    "Trachycarpus fortunei": ("טרכיקרפוס פורטוני",),
    "Triadica sebifera": ("ספיון השעווה", "ספיון השעוה"),
    "Ulmus americana": ("אולמוס אמרקאי", "בוקיצה אמריקנית", "בוקיצה אמרקאית"),
    "Ulmus parvifolia": (
        "אולמוס קטן עלים", "אולמוס קטן עלים סיני", "בוקיצה קטנת עלים", "בוקצייה קטנת עלים", "בוקציה קטנת עלים",
    ),
    "Vachellia tortilis": ("שיטה סלילנית", "שיטה סוככנית"),
    "Vitex agnus-castus": ("שייח אברהם", "שייח אברהם מעוצב"),
    "Washingtonia filifera": ("וושינגטוניה חוטית", "דקל וושינגטוניה חוטית"),
    "Washingtonia robusta": ("וושינגטוניה חסונה", "וושניגטוניה חסונה"),
    "Wodyetia bifurcata": ("וודיטיה ביפורקטה", "דקל זנב השועל", "זנב שועל"),
    "Zelkova serrata": ("זלקובה משורית", "זלקובנה מישורית"),
    "Ziziphus jujuba": ("שיזף סיני",),
    "Ziziphus spina-christi": ("שיזף מצוי",),
}

_GENERA: dict[str, tuple[str, ...]] = {
    "Acacia": ("שיטה", "שיטת"),
    "Acer": ("אדר",),
    "Ailanthus": ("אילנטה",),
    "Albizia": ("אלביציה",),
    "Annona": ("אנונה",),
    "Araucaria": ("אראוקריה",),
    "Bauhinia": ("בוהניה", "בוהיניה", "בוהניית"),
    "Bombax": ("בומבק", "בומבקס"),
    "Brachychiton": ("ברכיטון", "ברכיכיטון", "ברכיכטון", "בכיכטון"),
    "Calliandra": ("קליאנדרה",),
    "Callistemon": ("קליסטימון", "קליסטמון", "קלסטמון", "קילסטימון"),
    "Cassia": ("כסיה",),
    "Casuarina": ("קזוארינה", "קוזהרינה", "כוזהרינה"),
    "Ceiba": ("כורזיה", "כוריזיה"),
    "Celtis": ("מייש", "צייש"),
    "Citrus": ("הדר",),
    "Crataegus": ("עוזרר",),
    "Cupressus": ("ברוש", "ברווש"),
    "Cycas": ("ציקס", "צייקס"),
    "Dypsis": ("דיפסיס",),
    "Enterolobium": ("אנטרולוביום",),
    "Erythrina": ("אלמוגן",),
    "Eucalyptus": ("אקליפטוס", "איקליפטוס"),
    "Ficus": ("פיקוס",),
    "Fraxinus": ("מילה",),
    "Gleditsia": ("גלדיציה",),
    "Grevillea": ("גרווילאה", "גרוילאה", "גרוולואה"),
    "Hibiscus": ("היביסקוס", "היבסקוס"),
    "Jatropha": ("יתרופה", "יתרופית"),
    "Juglans": ("אגוז",),
    "Juniperus": ("ערער",),
    "Kigelia": ("קיגליה",),
    "Koelreuteria": ("קלוריוטריה", "כלורוטריה", "פנסית"),
    "Lagerstroemia": ("לגוסטרמיה", "לגרסטרמיה", "לגרסטרמיית"),
    "Livistona": ("ליוויסטונה",),
    "Magnolia": ("מגנוליה",),
    "Melaleuca": ("מללויקה",),
    "Morus": ("תות",),
    "Parkinsonia": ("פרקינסוניה",),
    "Peltophorum": ("פאלתפורום", "פלטופורום"),
    "Phoenix": ("תמר",),
    "Pinus": ("אורן",),
    "Pistacia": ("אלה",),
    "Platanus": ("דולב",),
    "Populus": ("צפצפה",),
    "Prosopis": ("ינבוט",),
    "Prunus": ("שזיף",),
    "Pyrus": ("אגס",),
    "Quercus": ("אלון",),
    "Robinia": ("רובינה",),
    "Sabal": ("סבל",),
    "Salix": ("ערבה",),
    "Schefflera": ("שיפלרה",),
    "Styphnolobium": ("סיפורה", "ספורה"),
    "Syzygium": ("סיזיגיום", "סיזיגיון", "סיזגיום"),
    "Tabebuia": ("טבבויה",),
    "Tamarix": ("אשל",),
    "Tecoma": ("טקומן", "טוקומן"),
    "Thuja": ("תויה", "תוויה", "טויה"),
    "Ulmus": ("אולמוס", "בוקיצה", "בוקציה"),
    "Washingtonia": ("וושינגטוניה",),
    "Palm": ("דקל", "דקלים"),
}


def _inverted(table: dict[str, tuple[str, ...]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, spellings in table.items():
        for spelling in spellings:
            key = hebrew_name_key(spelling)
            if out.setdefault(key, name) != name:
                raise ValueError(f"{spelling!r} is both {out[key]} and {name}")
    return out


HEBREW_SPECIES: dict[str, str] = _inverted(_SPECIES)
HEBREW_GENERA: dict[str, str] = _inverted(_GENERA)

# `דקל וושינגטוניה`, `דקל-סבל`: "palm", then the genus.
_PALM = "דקל"


def species_from_hebrew_name(value: str | None) -> str | None:
    """A published Hebrew tree name as a species value, or ``None``."""
    words = _words(value)
    if not words:
        return None
    whole = HEBREW_SPECIES.get("".join(words))
    if whole is not None:
        return whole
    if words[0] == _PALM and len(words) > 1 and words[1] in HEBREW_GENERA:
        return HEBREW_GENERA[words[1]]
    return HEBREW_GENERA.get(words[0])
