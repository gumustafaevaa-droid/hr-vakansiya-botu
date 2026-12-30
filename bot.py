"""HR və Payroll vakansiya botu (bir faylda).
python bot.py = bir dövrə | python bot.py yoxla = mənbələri yoxla | python bot.py server = dayanmadan işlə
Token bura YAZILMIR: GitHub Secrets və ya .env faylında BOT_TOKEN."""
import json
import logging
import os
import re
import sqlite3
import sys
import time
from collections import Counter
from dataclasses import dataclass
from dataclasses import dataclass, field
from datetime import date
from datetime import date, datetime, timedelta
from datetime import date, timedelta
from datetime import datetime, timedelta
from datetime import timedelta, timezone
from difflib import SequenceMatcher
from html import escape
from urllib.parse import quote, urljoin, urlsplit
from urllib.parse import urlencode
from urllib.parse import urljoin, urlsplit
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
import requests
from bs4 import BeautifulSoup

log = logging.getLogger("bot")
config = filters = report = app = sys.modules[__name__]


# ═════ CONFIG: Bütün ayarlar bir yerdə. Gizli açarlar burada YOX, .env və ya GitHub Secrets-dədir. ═════
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("CHAT_ID", "").strip()
DB_PATH = os.getenv("DB_PATH", "data/vakansiya.db")
USE_PLAYWRIGHT = os.getenv("USE_PLAYWRIGHT", "0") == "1"
BAKU = timezone(timedelta(hours=4))

USER_AGENT = "HRVakansiyaBot/1.0 (HR vacancy alerts; hourly; respects robots.txt)"
DELAY = 1.5                 # eyni sayta sorğular arasında saniyə
DETAILS_PER_SOURCE = 15     # bir dövrədə bir mənbədən ən çox neçə elan açılsın
MAYBE_PER_SOURCE = 4        # adında HR olmayan, amma şübhəli elanlardan neçəsi yoxlansın
POSTS_PER_RUN = 8           # bir dövrədə qrupa ən çox neçə elan göndərilsin
MAX_AGE_DAYS = 14           # bundan köhnə elan ayrıca mesaj kimi göndərilmir
NO_DEADLINE_DAYS = 30       # son tarixi yazılmayan elan neçə gün aktiv sayılsın
QUIET = (22, 8)             # bu saatlar arasında mesaj səssiz gəlir (Bakı)
DAILY_HOUR = 20             # gündəlik hesabat
LINKEDIN_HOUR = 9           # LinkedIn linkləri gündə bir dəfə bu saatda
PERIOD_HOUR = 10            # həftəlik (B.e.) və aylıq (ayın 1-i) hesabat

BOSS_CATEGORIES = [143, 105, 52, 119]   # Heyətin idarəolunması, İnzibati dəstək, Mühasib, Təlimçi
HELLOJOB_QUERIES = ["HR", "insan resursları", "payroll", "əməkhaqqı", "recruiter", "kadr", "işə qəbul", "təlim"]
GLORRI_COMPANIES = ["pashabank", "abc-telecom", "matanata", "landauschool", "pre", "unibank", "bankrespublika",
                    "azerpost", "azal", "ady", "irtelecom", "tabaterra", "azerimed", "fincaazerbaijan"]
GLORRI_COMPANIES_PER_RUN = 4            # şirkət karyera səhifələri növbə ilə yoxlanır
TELEGRAM_CHANNELS = ["azvakaz", "jobsearchazerbaijan", "hellojobaz", "bossaz", "evakansiya"]

# LinkedIn səhifələri oxunmur: bot yalnız hazır axtarış linki verir, nəticəni istifadəçi özü açır
LINKEDIN_SEARCHES = ["HR", "Payroll", "Recruiter", "Talent Acquisition", "Compensation and Benefits", "HR Business Partner",
                     "Learning and Development", "İnsan resursları"]
LINKEDIN_LOCATION = "Azerbaijan"

# Avtomatik oxunmayan mənbələr (səbəbi ilə)
UNAVAILABLE = {
    "LinkedIn Jobs": "robots.txt avtomatik oxumanı qadağan edir, əvəzinə /linkedin hazır axtarış linklərini verir",
    "Job.az": "yoxlanışda sayt cavab vermədi",
}


# ═════ TEXT: Mətn, tarix və maaş köməkçiləri. ═════
_FOLD = str.maketrans({"ə": "e", "Ə": "e", "ı": "i", "I": "i", "İ": "i", "ş": "s", "Ş": "s", "ç": "c", "Ç": "c",
                       "ğ": "g", "Ğ": "g", "ö": "o", "Ö": "o", "ü": "u", "Ü": "u", "ё": "е", "Ё": "е", "\xa0": " "})


def today() -> date:
    return datetime.now(BAKU).date()


def fold(s: str | None) -> str:
    """Azərbaycan hərflərini sadələşdirir ki, 'Əməkhaqqı' və 'emekhaqqi' eyni sayılsın."""
    s = (s or "").translate(_FOLD).lower().replace("\u0307", "")
    return re.sub(r"\s+", " ", s).strip()


def clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def cut(s: str, n: int) -> str:
    s = clean(s)
    return s if len(s) <= n else s[: n - 1].rsplit(" ", 1)[0] + "…"


_MONTHS = {}
for _i, _names in enumerate([
    "yanvar yan january jan января янв", "fevral fev february feb февраля фев", "mart mar march марта мар",
    "aprel apr april апреля апр", "may мая май", "iyun iyn june jun июня июн", "iyul iyl july jul июля июл",
    "avqust avq august aug августа авг", "sentyabr sen sent september sep sept сентября сен",
    "oktyabr okt october oct октября окт", "noyabr noy november nov ноября ноя", "dekabr dek december dec декабря дек",
], 1):
    for _n in _names.split():
        _MONTHS[_n] = _i
_MRE = "|".join(sorted(_MONTHS, key=len, reverse=True))


def parse_date(s: str | None, ref: date | None = None) -> date | None:
    ref = ref or today()
    f = fold(s)
    if not f:
        return None

    def mk(y, m, d):
        try:
            return date(int(y), int(m), int(d))
        except ValueError:
            return None

    if m := re.search(r"\b(20\d\d)-(\d\d)-(\d\d)", f):
        return mk(*m.groups())
    if m := re.search(r"\b(\d{1,2})[./-](\d{1,2})[./-](20\d\d)\b", f):
        return mk(m[3], m[2], m[1])
    if m := re.search(rf"\b(\d{{1,2}})(?:-?ci|-?cu)? ({_MRE})\b\.?,? ?(20\d\d)?", f):
        if m[3]:
            return mk(m[3], _MONTHS[m[2]], m[1])
        opts = [d for y in (ref.year - 1, ref.year, ref.year + 1) if (d := mk(y, _MONTHS[m[2]], m[1]))]
        return min(opts, key=lambda d: abs((d - ref).days)) if opts else None   # il yazılmayıbsa, ən yaxın il
    if re.search(r"\b(bu gun|today|сегодня)\b", f) or re.search(r"\d+ (saat|deqiqe) evvel", f):
        return ref
    if re.search(r"\b(dunen|yesterday|вчера)\b", f):
        return ref - timedelta(days=1)
    if m := re.search(r"\b(\d+) (gun|hefte|ay) evvel", f):
        return ref - timedelta(days=int(m[1]) * {"gun": 1, "hefte": 7, "ay": 30}[m[2]])
    return None


_NUM = r"(\d{1,3}(?:[ .,]\d{3})+|\d{3,5})"
_CUR = r"(?:azn|₼|manat|ман)"


def parse_salary(s: str | None) -> tuple[int | None, int | None]:
    """Yalnız AZN ilə açıq yazılmış məbləğ. Tapılmasa (None, None): heç nə uydurulmur."""
    f = fold(s)

    def num(x):
        v = int(re.sub(r"\D", "", x))
        return v if 150 <= v <= 50000 else None

    if m := re.search(rf"{_NUM} ?{_CUR}? ?(?:-|–|—|den|dan) ?{_NUM} ?{_CUR}", f):
        a, b = num(m[1]), num(m[2])
        if a and b and a <= b:
            return a, b
    m = re.search(rf"{_NUM} ?{_CUR}", f) or re.search(rf"{_CUR} ?{_NUM}", f)
    if m and (v := num(m[1])):
        if re.search(r"-? ?(dek|qeder)\b|\bup to\b|\bдо\b", f):
            return None, v
        if re.search(r"-? ?(den|dan)\b|\bfrom\b|\bот\b", f):
            return v, None
        return v, v
    return None, None


def years(s: str | None) -> int | None:
    """Təcrübə tələbi: ən azı neçə il."""
    f = fold(s)
    if re.search(r"tecrubesiz|telimsiz|teleb olunmur|without experience|без опыта", f):
        return 0
    m = re.search(r"\b(\d{1,2}) ?(?:[-–] ?\d{1,2})? ?\+? ?(?:-?ci )?(?:il|years?|yrs|лет|год)", f)
    return int(m[1]) if m and int(m[1]) <= 20 else None


def norm_company(s: str | None) -> str:
    f = re.sub(r"[^\w ]", " ", fold(s))
    f = re.sub(r"\b(mmc|asc|qsc|llc|ltd|ojsc|cjsc|oao|ooo|ооо|sirketi|sirketler|qrupu|group|holdinq|holding|company|azerbaijan|azerbaycan)\b", " ", f)
    return re.sub(r"\s+", " ", f).strip()


def norm_title(s: str | None) -> str:
    f = re.sub(r"[^\w ]", " ", fold(s))
    f = re.sub(r"\b(vakansiyasi|vakansiya|teleb olunur|axtarilir)\b", " ", f)
    return re.sub(r"\s+", " ", f).strip()


# ═════ FILTERS: Elan HR/Payroll sahəsinə aiddirmi, hansı kateqoriyadandır, hansı bacarıqları istəyir. ═════
# Bütün şablonlar fold() olunmuş (sadə hərfli) mətn üzərində işləyir.
_YES = re.compile(r"""
  \bhr(bp|bps|d|is|m)?\b | human\ (resources?|capital) | people\ (partner|operations|and\ culture|&\ culture|analytics)
| recruit | talent\ (acquisition|management|partner|sourc) | headhunt | \bsourcer\b
| payroll | \bc\ ?&\ ?b\b | compensation | total\ rewards? | learning\ (and|&)\ development | \bl\ ?&\ ?d\b
| training\ (specialist|manager|coordinator|officer) | employer\ brand | (labou?r|employee)\ relations
| insan\ (resurs|kapital) | \bkadr | ise\ qebul | istedad | emek\ ?haqqi | emek\ (munasibet|qanunvericiliy|huquq)
| \bemas\b | personalin?\ idare | heyetin?\ idare | isci\ (heyeti|munasibet) | kompensasiya | mukafatlandirma
| telim\ (ve\ inkisaf|uzre|mutexessis|menecer|sobe|departament) | \btelim(ci)?\b.*\b(korporativ|mutexessis)
| кадр(ов|ы|ам) | рекрут | эйчар | управлени\w*\ персонал | подбор\w*\ персонал | расч[её]т\w*\ (заработн|зарплат)
| человечески\w*\ ресурс | обучени\w*\ (и\ развит|персонал)
""", re.X)
_NO = re.compile(r"fitnes|idman|tibbi personal|xidmet personali|muellim|repetitor|personal trainer|surucu kadr|foto kadr|satici")
_MAYBE = re.compile(r"ofis (menecer|administrator)|office manager|inzibati|administrat|muhasib|accountant|бухгалтер|"
                    r"emeliyyat(lar)? (uzre )?(menecer|mutexessis)|operations (specialist|coordinator)|telimci|trainer|"
                    r"koordinator|coordinator|karguzar|sened|katib|assistant")

_BODY = [re.compile(p) for p in (
    r"emek muqavile", r"\bemas\b|e-?sosial", r"emek mecelle|emek qanunvericiliy|labou?r (code|law)|трудов\w+ кодекс",
    r"ise qebul|recruit|подбор персонал", r"kadr (ucot|sened|inzibatcilig|isi)|кадров\w+ (учет|делопроизвод)",
    r"sexsi is(ler|in)|personnel files|личн\w+ дел", r"mezuniyyet.{0,40}(emr|senedl|ucot|hesabl)|leave (record|management)",
    r"tabel|timesheet|attendance", r"emek ?haqqi\w* (hesabla|cedvel|fond)|payroll|начислени\w+ заработн",
    r"onboarding|adaptasiya proses", r"namizedler\w* (secim|axtar|musahibe)|candidate (sourc|screen|interview)",
    r"performans\w* (idare|qiymetlendir)|performance (management|review)", r"telim (ehtiyac|plan|proqram)|training needs",
)]


def title_match(title: str) -> str:
    """'yes' | 'maybe' | 'no'"""
    f = fold(title).replace("-", " ").replace("_", " ")
    if _NO.search(f) and not re.search(r"\bhr\b|insan resurs", f):
        return "no"
    if _YES.search(f):
        return "yes"
    return "maybe" if _MAYBE.search(f) else "no"


def body_score(text: str) -> int:
    f = fold(text)
    return sum(1 for p in _BODY if p.search(f))


CATEGORIES = ["HR", "Payroll", "Recruitment", "C&B", "HR Operations", "L&D", "Digər"]
_CAT = [
    ("Payroll", r"payroll|emek ?haqqi|расч[её]т\w* (заработн|зарплат)"),
    ("C&B", r"\bc ?& ?b\b|compensation|kompensasiya|mukafatlandirma|total rewards?"),
    ("Recruitment", r"recruit|talent acq|headhunt|sourcer|ise qebul|istedad|рекрут|подбор"),
    ("L&D", r"\btelim|training|learning|\bl ?& ?d\b|обучени"),
    ("HR Operations", r"\bemas\b|\bkadr|hris\b|operations|emeliyyat|administrat|inzibatci|emek (munasibet|qanun|huquq)|кадр"),
    ("HR", r"\bhr|human|people|insan (resurs|kapital)|personal|heyet|эйчар|персонал|ресурс"),
]


def category(title: str) -> str:
    f = fold(title).replace("-", " ")
    return next((c for c, p in _CAT if re.search(p, f)), "Digər")


_ROLES = [
    ("Payroll mütəxəssisi", r"payroll|emek ?haqqi"), ("C&B mütəxəssisi", r"\bc ?& ?b\b|compensation|kompensasiya"),
    ("HR Business Partner", r"hrbp|business partner|biznes (terefdas|partnyor)"),
    ("Recruiter / İşə qəbul", r"recruit|talent acq|ise qebul|istedad|рекрут|подбор"),
    ("Təlim və inkişaf", r"\btelim|training|learning|\bl ?& ?d\b"),
    ("HR təcrübəçi", r"intern\b|tecrube|trainee|стаж"),
    ("HR rəhbər / müdir", r"direktor|director|\bhead\b|mudir|rehber|руководител|chief"),
    ("HR menecer", r"manager|menecer|менеджер"), ("HR köməkçi", r"assist|komekci|asistent"),
    ("Kadr / ƏMAS üzrə mütəxəssis", r"\bkadr|\bemas\b|emek (munasibet|qanun)|кадр"),
    ("HR analitik / HRIS", r"analiti|analyt|hris\b"),
    ("HR generalist", r"generalist"), ("HR mütəxəssis", r"specialist|mutexessis|специалист"),
]


def role(title: str) -> str:
    f = fold(title).replace("-", " ")
    return next((r for r, p in _ROLES if re.search(p, f)), "Digər HR vəzifəsi")


PROGRAMS = {
    "Excel": r"\bexcel\b|ms office|microsoft office", "ƏMAS": r"\bemas\b|emek ve mesgulluq altsistem",
    "1C": r"\b1[cс]\b", "SAP": r"\bsap\b", "HRIS / HR proqramı": r"\bhris\b|\bhrms\b|hr (sistem|proqram|software)",
    "Power BI": r"power ?bi", "Oracle": r"\boracle\b", "SuccessFactors": r"success ?factors", "PowerPoint": r"power ?point",
}
SKILLS = {
    "Əmək qanunvericiliyi": r"emek (mecelle|qanunvericiliy)|labou?r (code|law)|трудов\w+ (кодекс|законодат)",
    "İşə qəbul / müsahibə": r"ise qebul|musahibe|recruit|подбор", "Kadr uçotu": r"kadr (ucot|sened|isi)|кадров\w+",
    "Əməkhaqqı hesablanması": r"emek ?haqqi\w* hesabla|payroll|расчет\w* зар", "Təlim və inkişaf": r"telim|training|обучени",
    "Performans idarəetməsi": r"performan|kpi\b", "Ünsiyyət bacarığı": r"unsiyyet|kommunikasiya|communication|коммуник",
    "Komanda ilə iş": r"komanda|teamwork|team player|команд", "Analitik düşüncə": r"analitik|analytic|аналитич",
    "Hesabatlıq": r"hesabat|report|отчет", "Onboarding / adaptasiya": r"onboarding|adaptasiya|адаптац",
}
LANGS = {"İngilis dili": r"ingilis|english|английск", "Rus dili": r"\brus\b|russian|русск", "Türk dili": r"turk dili|turkish|турецк"}


def found(table: dict, text: str) -> list[str]:
    f = fold(text)
    return [k for k, p in table.items() if re.search(p, f)]


# ═════ FETCH: Nəzakətli HTTP: robots.txt-yə əməl edir, sorğular arasında gözləyir. ═════
class FetchError(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


class Fetcher:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": config.USER_AGENT, "Accept-Language": "az,en;q=0.7,ru;q=0.5"})
        self.robots, self.last = {}, {}

    def _raw(self, url):
        host = urlsplit(url).netloc
        wait = config.DELAY - (time.monotonic() - self.last.get(host, -99))
        if wait > 0:
            time.sleep(wait)
        try:
            return self.s.get(url, timeout=20)
        except requests.RequestException as e:
            raise FetchError(f"{type(e).__name__}") from None
        finally:
            self.last[host] = time.monotonic()

    def allowed(self, url) -> bool:
        p = urlsplit(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self.robots:
            try:
                r = self._raw(base + "/robots.txt")
            except FetchError as e:
                self.robots[base] = e                      # sayt cavab vermir
            else:
                rp = RobotFileParser()
                if r.status_code >= 500 or r.status_code in (401, 403, 429):
                    rp.disallow_all = True                 # qaydanı oxuya bilmiriksə, daxil olmuruq
                elif r.status_code >= 400:
                    rp.allow_all = True
                else:
                    rp.parse(r.text.splitlines())
                self.robots[base] = rp
        rp = self.robots[base]
        if isinstance(rp, FetchError):
            raise FetchError(f"sayt cavab vermir ({rp})")
        return rp.can_fetch(config.USER_AGENT, url)

    def get(self, url) -> tuple[str, str]:
        """(mətn, son ünvan). İcazə yoxdursa və ya xəta varsa FetchError."""
        if not self.allowed(url):
            raise FetchError("robots.txt icazə vermir")
        r = self._raw(url)
        if r.status_code >= 500:
            time.sleep(2)
            r = self._raw(url)
        if r.status_code != 200:
            raise FetchError(f"HTTP {r.status_code}", r.status_code)
        if r.url != url and not self.allowed(r.url):
            raise FetchError("yönləndirilən ünvana robots.txt icazə vermir")
        if "charset" not in r.headers.get("content-type", "").lower():
            r.encoding = "utf-8"
        return r.text, r.url

    def render(self, url) -> str:
        """Yalnız USE_PLAYWRIGHT=1 olanda: JavaScript ilə qurulan səhifə üçün."""
        if not self.allowed(url):
            raise FetchError("robots.txt icazə vermir")
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                b = p.chromium.launch()
                try:
                    pg = b.new_page(user_agent=config.USER_AGENT)
                    pg.goto(url, wait_until="networkidle", timeout=30000)
                    return pg.content()
                finally:
                    b.close()
        except Exception as e:
            raise FetchError(f"brauzer: {type(e).__name__}") from None


# ═════ PARSE: Elan səhifəsindən sahələri çıxarır. Tapılmayan sahə None qalır, təxmin yazılmır. ═════
@dataclass
class Vacancy:
    url: str
    source: str
    title: str = ""
    company: str | None = None
    salary: str | None = None
    location: str | None = None
    experience: str | None = None
    schedule: str | None = None
    duties: str | None = None
    requirements: str | None = None
    posted: date | None = None
    deadline: date | None = None
    apply: str | None = None
    text: str = ""
    expired: bool = False
    extra: dict = field(default_factory=dict)


# Bu başlıqdan sonrası BAŞQA elanlardır: onların maaşı, şirkəti bura qarışmamalıdır
_STOP = re.compile(r"^(oxsar|diger|benzer|similar|related|похожие|premium ve vip|son baxilan)\b.{0,12}\b(vakansiya|elan|is elan|jobs?|vacanc|вакансии)"
                   r"|^kateqoriya uzre rezume|^musahibeye hazirlas|^reqib statistika|^gelecek .* muraciet")
_EXPIRED = re.compile(r"^(vaxti bitib|bitib|aktiv deyil|vakansiya baglanib)\W*$|bu elanin vaxti bitib|^muddeti bitib|вакансия закрыта")
_DUTY = re.compile(r"^(\W*)(esas )?(vezifeler?|ohdelikler?|vezife (uzre )?ohdelik|is ohdelik|vezife ohdelik|gorec\w+ isler|tesvir\b|isin tesviri|"
                   r"vakansiya haqqinda|sizi hansi ohdelik|(job )?(duties|responsibilit|description)|(key|main) (duties|responsib)|обязанност|должностные)")
_REQ = re.compile(r"^(\W*)(esas |umumi )?(telebler|namized\w*( qarsi)? (dair )?teleb|vezife uzre teleb|bizim ucun uygun|axtardigimiz|"
                  r"(job )?requirements|qualifications|required|требован|ixtisas teleb)")
_END = re.compile(r"^(\W*)(is seraiti|is sertleri|biz\w* (ne )?teklif|teklif edirik|sirket ne|\w+ size ne teklif|we offer|what we offer|benefits|"
                  r"условия|мы предлагаем|muraciet|nece muraciet|how to apply|elan ?#|elan(in)? (kodu|nomre)|elaqe|qeyd:|cv ile|vakansiyaya muraciet|"
                  r"mesai|paylas|sikayet)")
CITIES = ["Bakı", "Sumqayıt", "Gəncə", "Abşeron", "Xırdalan", "Mingəçevir", "Şirvan", "Naxçıvan", "Lənkəran", "Şəki", "Quba",
          "Qəbələ", "Şamaxı", "Ağdam", "Şuşa", "Xankəndi", "Hacıqabul", "Salyan", "Bərdə", "Yevlax", "Kürdəmir", "İmişli",
          "Zaqatala", "Tovuz", "Qazax", "Şəmkir", "Xaçmaz", "Masallı", "Cəlilabad", "Sabirabad", "İsmayıllı"]
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def jsonld(soup) -> dict:
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except ValueError:
            continue
        stack = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack += x
            elif isinstance(x, dict):
                t = x.get("@type")
                if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                    return x
                stack += x.get("@graph") or []
    return {}


def _ld_salary(ld) -> str | None:
    b = ld.get("baseSalary")
    if not isinstance(b, dict):
        return None
    v = b.get("value")
    v = v if isinstance(v, dict) else {"value": v}
    cur = b.get("currency") or v.get("currency") or ""
    lo, hi, one = v.get("minValue"), v.get("maxValue"), v.get("value")

    def ok(x):
        try:
            return float(x) > 0 and f"{float(x):g}"
        except (TypeError, ValueError):
            return None
    lo, hi, one = ok(lo), ok(hi), ok(one)
    if not cur or not (lo or hi or one):
        return None
    if lo and hi:
        return f"{lo} - {hi} {cur}" if lo != hi else f"{lo} {cur}"
    return f"{lo} {cur}-dən" if lo else f"{hi} {cur}-dək" if hi else f"{one} {cur}"


def _lines(node) -> list[str]:
    for br in node.find_all("br"):
        br.replace_with("\n")
    out = []
    for blk in node.get_text("\n").split("\n"):
        if c := clean(blk):
            out.append(c)
    return out


def _label(lines, names, maxlen=80):
    """'Son tarix' / '29 yanvar 2027' (iki sətir) və ya 'Son tarix: 29.01.2027' (bir sətir)."""
    for i, ln in enumerate(lines):
        f = fold(ln)
        for n in names:
            if f.rstrip(" :") == n:
                nxt = next((x for x in lines[i + 1:i + 3] if x.strip(" :-–")), None)
                if nxt and len(nxt) <= maxlen:
                    return nxt
            elif re.match(re.escape(n) + r"( *[:–-] *| (?=\d))", f) and len(ln) <= maxlen + len(n):
                v = ln[len(n):].strip(" :–-")
                if v:
                    return v
            elif f.startswith(n + " razilas") and len(ln) < 60:
                return ln[len(n):].strip()
    return None


def _section(lines, start, stops):
    got = []
    on = False
    for ln in lines:
        f = fold(ln)
        if len(ln) < 90 and start.search(f):
            on = True
            rest = ln.split(":", 1)[1].strip() if ":" in ln else ""
            if rest:
                got.append(rest)
            continue
        if on and len(ln) < 90 and any(p.search(f) for p in stops):
            on = False
            if got:
                break
        if on:
            got.append(ln.lstrip("•-–·*✓▪● ").strip())
    return cut("; ".join(x.rstrip(";. ") for x in got if len(x) > 2), 1200) or None


def parse_detail(html: str, url: str, source: str, ref: date | None = None) -> Vacancy:
    soup = BeautifulSoup(html, "html.parser")
    ld = jsonld(soup)
    page_title = clean(soup.title.get_text()) if soup.title else ""
    for t in soup(["script", "style", "noscript", "svg", "nav", "footer", "form", "template"]):
        t.decompose()
    h1 = soup.find("h1")
    v = Vacancy(url=url, source=source)
    v.title = clean(ld.get("title")) or (clean(h1.get_text(" ")) if h1 else "")

    root = soup.find("main") or soup.body or soup
    lines = _lines(root)
    start = next((i for i, x in enumerate(lines) if v.title and fold(x) == fold(v.title)), 0)
    lines = lines[max(0, start - 6):]                       # başlıqdan yuxarıda şirkət və maaş ola bilər
    stop = next((i for i, x in enumerate(lines) if i > 6 and _STOP.search(fold(x)) and len(x) < 90), len(lines))
    lines = lines[:stop]
    v.text = "\n".join(lines)

    # Şirkət
    org = ld.get("hiringOrganization")
    v.company = clean(org.get("name") if isinstance(org, dict) else org) or None
    if not v.company:
        for a in root.find_all("a", href=re.compile(r"/(companies|company|sirket|sirketler|shirket)/[^/]+")):
            t = clean(a.get_text(" "))
            if 1 < len(t) < 80 and t in v.text and not re.search(r"vakansiya|elan|butun", fold(t)):
                v.company = t
                break
    if not v.company and (m := re.match(r"(.+?) şirkətində .+ vakansiyası", page_title)):
        v.company = m[1]
    if not v.company:
        meta = soup.find("meta", attrs={"name": "description"})
        if meta and (m := re.match(r"(.{2,80}?) şirkəti .+ vakansiya elan edir", clean(meta.get("content")))):
            v.company = m[1]

    # Maaş: yalnız etiket və ya başlığın yanındakı məbləğ
    v.salary = _ld_salary(ld) or _label(lines, ["emek haqqi", "emekhaqqi", "maas", "salary", "зарплата"])
    if not v.salary:
        for ln in lines[:16]:
            if len(ln) < 40 and (parse_salary(ln) != (None, None) or re.search(r"^razilasma", fold(ln))):
                v.salary = ln
                break
    if not v.salary:
        for ln in lines:
            if re.search(r"emek ?haqqi|maas|salary|зарплат", fold(ln)) and parse_salary(ln) != (None, None) and len(ln) < 160:
                v.salary = cut(ln, 100)
                break
    if v.salary and parse_salary(v.salary) == (None, None) and not re.search(r"razilas|musahibe|negotiab|договор|usd|eur|\$|€", fold(v.salary)):
        v.salary = None

    # Tarixlər
    v.posted = parse_date(ld.get("datePosted"), ref) or parse_date(_label(lines, ["paylasilib", "derc edilib", "yerlesme tarixi", "elan tarixi", "posted"]), ref)
    if not v.posted:
        for ln in lines:
            if re.search(r"tarixinde derc olunub", fold(ln)):
                v.posted = parse_date(ln, ref)
                break
    v.deadline = parse_date(ld.get("validThrough"), ref) or parse_date(_label(
        lines, ["son tarix", "bitme tarixi", "son muraciet tarixi", "muddeti bitib", "bitir", "deadline", "son muraciet"]), ref)
    if not v.posted:   # başlığın altında etiketsiz tarix (hellojob)
        for ln in lines[:16]:
            if len(ln) < 25 and (d := parse_date(ln, ref)) and d != v.deadline:
                v.posted = d
                break
    v.expired = any(_EXPIRED.search(fold(x)) for x in lines[:40])

    # Yer, qrafik, təcrübə
    loc = _label(lines, ["seher", "is yeri", "mekan", "unvan", "location"], 120)
    if not loc and isinstance(ld.get("jobLocation"), dict):
        ad = ld["jobLocation"].get("address")
        loc = clean(ad.get("addressLocality") or ad.get("streetAddress")) if isinstance(ad, dict) else clean(ad)
    if not loc:
        for ln in lines[:20]:
            if len(ln) < 60 and any(re.search(rf"\b{c}", ln) for c in CITIES):
                loc = ln
                break
    v.location = cut(loc, 100) if loc else None
    v.schedule = _label(lines, ["is qrafiki", "is rejimi", "vakansiya novu", "qrafik", "mesgulluq novu", "is novu"])
    if not v.schedule:
        m = next((ln for ln in lines[:20] if re.search(r"^(tam|yarim)[ -]stat$", fold(ln))), None)
        v.schedule = m
    desc = _lines(BeautifulSoup(ld.get("description") or "", "html.parser"))
    body = lines
    v.duties = _section(body, _DUTY, [_REQ, _END])
    v.requirements = _section(body, _REQ, [_DUTY, _END])
    if desc and not (v.duties and v.requirements):
        v.duties = v.duties or _section(desc, _DUTY, [_REQ, _END])
        v.requirements = v.requirements or _section(desc, _REQ, [_DUTY, _END])
        if len(" ".join(desc)) > 60:
            v.text += "\n" + "\n".join(desc)
            v.duties = v.duties or cut(" ".join(desc), 600)
    v.experience = _label(lines, ["is tecrubesi", "tecrube", "experience", "опыт"])
    if not v.experience or not re.search(r"\d|teleb olunmur|tecrubesiz", fold(v.experience)):
        v.experience = next((cut(x, 120) for x in re.split(r"[\n;]", v.text)
                             if re.search(r"tecrube|experience|опыт", fold(x)) and re.search(r"\d+ ?(\+|-|–|\d)* ?\+? ?(il|year|лет|год)", fold(x))), None)

    # Müraciət: e-mail və ya xarici link, yoxdursa elanın özü
    host = urlsplit(url).netloc.removeprefix("www.")
    mail = next((m for m in _EMAIL.findall(v.text) if not m.lower().endswith("@" + host)), None)
    link = None
    for a in root.find_all("a", href=True):
        if re.search(r"^(muraciet et|apply|cv gonder)", fold(a.get_text(" "))):
            u = urljoin(url, a["href"])
            if u.startswith("http") and urlsplit(u).netloc.removeprefix("www.") != host:
                link = u
                break
    v.apply = mail or link or url
    return v


# ═════ SOURCES: Hər mənbə 'Lead' (ilkin tapıntı) qaytarır. Yeni sayt əlavə etmək = yeni funksiya + SOURCES-ə bir sətir. ═════
@dataclass
class Lead:
    url: str
    title: str
    source: str
    company: str | None = None
    posted: date | None = None
    text: str = ""            # Telegram postunun mətni (səhifə açılmasa istifadə olunur)
    inactive: bool = False


def canonical(url: str) -> str:
    p = urlsplit(url)
    return f"https://{p.netloc.lower().removeprefix('www.')}{p.path.rstrip('/')}"


def _anchors(html, base, pattern):
    """Linklər və kartdakı başlıq (h2-h4 varsa o, yoxdursa linkin mətni)."""
    soup, out = BeautifulSoup(html, "html.parser"), {}
    for a in soup.find_all("a", href=True):
        u = urljoin(base, a["href"])
        if not re.search(pattern, u.split("?")[0]):
            continue
        h, box = a.find(["h2", "h3", "h4"]), a
        for _ in range(4):                       # "Müraciət et" düyməsinin başlığı kartın üst qatındadır
            if h or box.parent is None or len(box.parent.find_all("a", href=re.compile(pattern))) > 1:
                break
            box = box.parent
            h = box.find(["h2", "h3", "h4"])
        text = clean(a.get_text(" "))
        title = clean(h.get_text(" ")) if h else text
        k = canonical(u)
        if title and (k not in out or len(out[k][0]) < 3):
            out[k] = (title, text)
    return [(u, t, full) for u, (t, full) in out.items()]


def _sitemap(xml):
    for block in re.findall(r"<url>(.*?)</url>", xml, re.S):
        loc = re.search(r"<loc>\s*(.*?)\s*</loc>", block, re.S)
        if loc:
            mod = re.search(r"<lastmod>\s*(\d{4}-\d\d-\d\d)", block)
            yield loc[1].replace("&amp;", "&"), parse_date(mod[1]) if mod else None


def _many(fetch, urls):
    """Bir neçə səhifə: biri açılmasa, qalanları davam edir; heç biri açılmasa xəta."""
    err, ok = None, 0
    for u in urls:
        try:
            html, _ = fetch.get(u)
        except FetchError as e:
            err = e
            continue
        ok += 1
        yield u, html
    if not ok and err:
        raise err


def boss(f: Fetcher, db):
    urls = [f"https://boss.az/search/vacancies?categoryIds={c}" for c in config.BOSS_CATEGORIES]
    for base, html in _many(f, urls):
        for u, t, full in _anchors(html, base, r"boss\.az/vacancies/\d+$"):
            yield Lead(u, t, "Boss.az", inactive="aktiv deyil" in fold(full))


def hellojob(f, db):
    base = "https://www.hellojob.az"
    urls = [base + "/is-elanlari/inzibati/insan-resurslari"] + [f"{base}/vakansiyalar?q={quote(q)}" for q in config.HELLOJOB_QUERIES]
    for b, html in _many(f, urls):
        for u, t, _ in _anchors(html, b, r"hellojob\.az/vakansiya/[^/]+$"):
            yield Lead(u.replace("//hellojob", "//www.hellojob"), t, "Hellojob.az")


def _slug_title(url, tail):
    return re.sub(tail, "", url.rstrip("/").rsplit("/", 1)[1]).replace("-", " ")


def jobsearch(f, db):
    xml, _ = f.get("https://jobsearch.az/sitemap.xml")
    for u, _mod in _sitemap(xml):
        if re.search(r"/vacancies/.+-\d+$", u):
            yield Lead(u, _slug_title(u, r"-\d+$"), "Jobsearch.az")


def smartjob(f, db):
    index, _ = f.get("https://smartjob.az/sitemap.xml")
    maps = re.findall(r"https://smartjob\.az/sitemaps/jobs/\d+", index) or ["https://smartjob.az/sitemaps/jobs/1"]
    rows = [r for _, xml in _many(f, list(dict.fromkeys(maps))[-3:]) for r in _sitemap(xml) if "/vakansiyalar/" in r[0]]
    for u, _mod in sorted(rows, key=lambda r: r[1] or date.min, reverse=True):
        yield Lead(u, _slug_title(u, r"-[a-z0-9]{8}$"), "Smartjob.az")


def glorri(f, db):
    """Ümumi siyahı + şirkətlərin Glorri üzərindəki rəsmi karyera səhifələri (növbə ilə)."""
    base = "https://jobs.glorri.az"
    known = db.meta_json("glorri_companies", [])
    companies = list(dict.fromkeys(config.GLORRI_COMPANIES + known))
    pos = int(db.meta("glorri_pos", "0")) % len(companies)
    take = [companies[(pos + i) % len(companies)] for i in range(min(config.GLORRI_COMPANIES_PER_RUN, len(companies)))]
    db.set_meta("glorri_pos", str(pos + len(take)))
    for b, html in _many(f, [base + "/"] + [f"{base}/companies/{c}" for c in take]):
        for u, t, _ in _anchors(html, b, r"jobs\.glorri\.az/vacancies/[^/]+/[^/]+$"):
            slug = u.split("/vacancies/")[1].split("/")[0]
            if slug not in companies:
                companies.append(slug)
            yield Lead(u, t, "Glorri")
    db.set_meta_json("glorri_companies", companies[:150])


def azvak(f, db):
    for b, html in _many(f, ["https://azvak.az/"]):
        for u, t, _ in _anchors(html, b, r"azvak\.az/vakansiyalar/[^/]+/\d+$"):
            yield Lead(u, t, "Azvak.az")


_LINKS = re.compile(r"^https?://(?:www\.)?(azvak\.az/vakansiyalar/|jobsearch\.az/vacancies/|hellojob\.az/vakansiya/|boss\.az/vacancies/|"
                    r"smartjob\.az/vakansiyalar/|jobs\.glorri\.(?:az|com)/vacancies/|buff\.ly/)")


def telegram_posts(html, channel):
    """Kanalın açıq veb-görünüşü. Siyahı postunda hər sətir ayrıca elandır."""
    soup = BeautifulSoup(html, "html.parser")
    for post in soup.select("div.tgme_widget_message[data-post]"):
        body = post.select_one(".tgme_widget_message_text")
        if not body:
            continue
        tm = post.select_one("a.tgme_widget_message_date time")
        posted = parse_date(tm.get("datetime")) if tm else None
        purl = "https://t.me/" + post["data-post"]
        for br in body.find_all("br"):
            br.replace_with("\n")
        for a in body.find_all("a", href=True):      # linki öz sətrində saxlayırıq
            if _LINKS.match(a["href"]):
                a.append(f" {a['href']} ")
        lines = [clean(x) for x in body.get_text().split("\n") if clean(x)]
        pairs, prev = [], ""
        for ln in lines:
            urls = [u for u in re.findall(r"https?://\S+", ln) if _LINKS.match(u)]
            name = clean(re.sub(r"https?://\S+", "", ln)).strip("-–—:•▪➡👉 ")
            name = re.sub(r"^\d+\s*[.)]\s*", "", name)
            if urls:
                pairs.append((name if len(name) > 2 else prev, urls[0]))
            if len(name) > 2:
                prev = name
        text = "\n".join(re.sub(r"https?://\S+", "", x) for x in lines)
        src = f"Telegram @{channel}"
        if pairs:
            for name, u in pairs:
                yield Lead(u, name, src, posted=posted, text=text if len(pairs) == 1 else "")
        elif lines:
            head = next((x for x in lines[:6] if len(x) > 4 and re.search(r"\w{3}", x)), lines[0])
            head = next((x for x in lines[:8] if len(x) < 120 and title_match(x) == "yes"), head)
            yield Lead(purl, head[:120], src, posted=posted, text=text)


def telegram(f, db):
    for u, html in _many(f, [f"https://t.me/s/{c}" for c in config.TELEGRAM_CHANNELS]):
        yield from telegram_posts(html, u.rsplit("/", 1)[1])


SOURCES = {"Boss.az": boss, "Hellojob.az": hellojob, "Jobsearch.az": jobsearch, "Smartjob.az": smartjob,
           "Glorri": glorri, "Azvak.az": azvak, "Telegram kanalları": telegram}


# ═════ DB: SQLite bazası: elanlar, görülmüş linklər, mənbə vəziyyəti. ═════
SCHEMA = """
CREATE TABLE IF NOT EXISTS vacancies(
  id INTEGER PRIMARY KEY, url TEXT UNIQUE, source TEXT, also TEXT DEFAULT '', title TEXT, company TEXT, category TEXT, role TEXT,
  salary TEXT, sal_min INTEGER, sal_max INTEGER, location TEXT, experience TEXT, exp_years INTEGER, schedule TEXT,
  duties TEXT, requirements TEXT, posted TEXT, deadline TEXT, apply TEXT, text TEXT,
  n_title TEXT, n_company TEXT, first_seen TEXT, counted_on TEXT, checked TEXT,
  active INTEGER DEFAULT 1, sent INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS i_v ON vacancies(active, counted_on);
CREATE TABLE IF NOT EXISTS seen(url TEXT PRIMARY KEY, why TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS sources(name TEXT PRIMARY KEY, ok INTEGER, note TEXT, leads INTEGER, last_ok TEXT, last_run TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


class DB:
    def __init__(self, path=None):
        path = path or config.DB_PATH
        if path != ":memory:" and os.path.dirname(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
        self.c = sqlite3.connect(path)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA)

    def q(self, sql, *a):
        return self.c.execute(sql, a).fetchall()

    def run(self, sql, *a):
        with self.c:
            return self.c.execute(sql, a)

    def meta(self, k, default=None):
        r = self.q("SELECT v FROM meta WHERE k=?", k)
        return r[0][0] if r else default

    def set_meta(self, k, v):
        self.run("INSERT INTO meta VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", k, str(v))

    def meta_json(self, k, default):
        v = self.meta(k)
        return json.loads(v) if v else default

    def set_meta_json(self, k, v):
        self.set_meta(k, json.dumps(v, ensure_ascii=False))

    # ── görülmüş linklər ──
    def is_seen(self, url):
        return bool(self.q("SELECT 1 FROM seen WHERE url=? UNION SELECT 1 FROM vacancies WHERE url=?", url, url))

    def mark_seen(self, url, why, day: date):
        self.run("INSERT OR IGNORE INTO seen VALUES(?,?,?)", url, why, day.isoformat())

    # ── elanlar ──
    def duplicate(self, v: Vacancy, day: date):
        """Eyni şirkət + eyni vəzifə son 45 gündə varsa, təkrardır (başqa saytda olsa belə)."""
        nt, nc = norm_title(v.title), norm_company(v.company)
        since = (day - timedelta(days=45)).isoformat()
        for r in self.q("SELECT id,url,source,also,n_title,n_company,text,deadline FROM vacancies WHERE first_seen>=?", since):
            same_t = nt == r["n_title"] or SequenceMatcher(None, nt, r["n_title"]).ratio() >= 0.92
            if not same_t:
                continue
            a, b = set(nc.split()), set((r["n_company"] or "").split())
            if a and b:
                if a <= b or b <= a:
                    return r
            elif len(v.text) > 120 and SequenceMatcher(None, v.text[:600], (r["text"] or "")[:600]).ratio() > 0.75:
                return r
        return None

    def add(self, v: Vacancy, now: datetime) -> str:
        """'new' | 'dup'"""
        day = now.date()
        if r := self.duplicate(v, day):
            if v.source != r["source"] and v.source not in (r["also"] or ""):
                self.run("UPDATE vacancies SET also=trim(also||', '||?, ', ') WHERE id=?", v.source, r["id"])
            if v.deadline and not r["deadline"]:
                self.run("UPDATE vacancies SET deadline=? WHERE id=?", v.deadline.isoformat(), r["id"])
            self.mark_seen(v.url, "təkrar", day)
            return "dup"
        # Bot işə düşməzdən əvvəlki elanlar "yeni" sayılmır ki, hesabat şişməsin
        started = date.fromisoformat(self.meta("started_on") or day.isoformat())
        old = v.posted and v.posted < started
        unknown_start = not v.posted and (day - started).days < 2
        counted = v.posted if old else None if unknown_start else day
        too_old = (v.posted and (day - v.posted).days > config.MAX_AGE_DAYS) or unknown_start
        lo, hi = parse_salary(v.salary)
        iso = lambda d: d.isoformat() if d else None
        self.run("""INSERT INTO vacancies(url,source,title,company,category,role,salary,sal_min,sal_max,location,experience,exp_years,
                    schedule,duties,requirements,posted,deadline,apply,text,n_title,n_company,first_seen,counted_on,checked,sent)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                 v.url, v.source, v.title, v.company, filters.category(v.title), filters.role(v.title), v.salary, lo, hi, v.location,
                 v.experience, years(v.experience), v.schedule, v.duties, v.requirements, iso(v.posted), iso(v.deadline), v.apply,
                 v.text[:8000], norm_title(v.title), norm_company(v.company), day.isoformat(), iso(counted), day.isoformat(),
                 2 if too_old else 0)                       # 2 = ayrıca göndərilmir, amma siyahıda var
        return "new"

    def expire(self, day: date) -> int:
        cut = (day - timedelta(days=config.NO_DEADLINE_DAYS)).isoformat()
        return self.run("""UPDATE vacancies SET active=0 WHERE active=1 AND (deadline<? OR
                           (deadline IS NULL AND coalesce(posted,first_seen)<?))""", day.isoformat(), cut).rowcount

    def source_status(self, name, ok, note, leads, now: datetime):
        t = now.isoformat(timespec="minutes")
        self.run("""INSERT INTO sources VALUES(?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET ok=excluded.ok, note=excluded.note,
                    leads=excluded.leads, last_ok=coalesce(excluded.last_ok,last_ok), last_run=excluded.last_run""",
                 name, int(ok), note, leads, t if ok else None, t)


# ═════ TELEGRAM: Telegram Bot API və mesaj formatı. ═════
LIMIT = 4000


class Telegram:
    def __init__(self, token=None):
        self.token = token or config.BOT_TOKEN

    def call(self, method, **p):
        for _ in range(3):
            try:
                r = requests.post(f"https://api.telegram.org/bot{self.token}/{method}", json=p, timeout=70).json()
            except (requests.RequestException, ValueError) as e:
                log.warning("Telegram %s: %s", method, type(e).__name__)     # URL-də token var, tam xəta yazılmır
                time.sleep(2)
                continue
            if r.get("ok"):
                return r
            wait = (r.get("parameters") or {}).get("retry_after")
            if wait:
                time.sleep(min(wait, 60) + 1)
                continue
            log.warning("Telegram %s: %s", method, r.get("description"))
            return r
        return {"ok": False, "description": "cavab yoxdur"}

    def send(self, chat, text, silent=False, button=None, reply_to=None):
        p = dict(chat_id=chat, text=text, parse_mode="HTML", disable_notification=silent, link_preview_options={"is_disabled": True})
        if button:
            p["reply_markup"] = {"inline_keyboard": [[{"text": button[0], "url": button[1]}]]}
        if reply_to:
            p["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
        return self.call("sendMessage", **p)


ICON = {"HR": "👥", "Payroll": "💰", "Recruitment": "🎯", "C&B": "🏆", "HR Operations": "🗂", "L&D": "🎓", "Digər": "📌"}


def day(iso):
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}" if iso else None


def bullets(s, n=5, width=130):
    parts = [x.strip() for x in s.split("; ") if len(x.strip()) > 3]
    return "\n".join("• " + escape(cut(x, width)) for x in parts[:n]) + ("\n• …" if len(parts) > n else "")


def card(v) -> str:
    """Elanın mesajı. Tapılmayan məlumat 'göstərilməyib' yazılır və ya buraxılır."""
    e = lambda x: escape(x) if x else "göstərilməyib"
    out = [f"{ICON[v['category']]} <b>{escape(cut(v['title'], 150))}</b>  #{v['category'].replace(' ', '_').replace('&', 'and')}",
           f"🏢 {e(v['company'])}", f"💵 Əməkhaqqı: {e(v['salary'])}"]
    for icon, name, key in (("📍", "İş yeri", "location"), ("🧭", "Təcrübə", "experience"), ("🕘", "İş qrafiki", "schedule")):
        if v[key]:
            out.append(f"{icon} {name}: {escape(v[key])}")
    if v["duties"]:
        out.append(f"\n<b>Öhdəliklər</b>\n{bullets(v['duties'])}")
    if v["requirements"]:
        out.append(f"\n<b>Tələblər</b>\n{bullets(v['requirements'])}")
    out.append(f"\n📅 Paylaşılıb: {day(v['posted']) or 'göstərilməyib'}\n⏳ Son tarix: {day(v['deadline']) or 'göstərilməyib'}")
    if v["apply"] and "@" in v["apply"] and not v["apply"].startswith("http"):
        out.append(f"✉️ {escape(v['apply'])}")
    src = v["source"] + (f", {v['also']}" if v["also"] else "")
    out.append(f"🔎 Mənbə: {escape(src)}")
    return "\n".join(out)


def link_of(v):
    return v["apply"] if (v["apply"] or "").startswith("http") else v["url"]


def list_messages(rows, head) -> list[str]:
    """Uzun siyahını Telegram limitinə uyğun mesajlara bölür."""
    msgs, cur, cat = [], head, None
    for v in rows:
        block = ""
        if v["category"] != cat:
            cat = v["category"]
            block = f"\n\n{ICON[cat]} <b>{escape(cat)}</b>"
        dl = f", son tarix {day(v['deadline'])}" if v["deadline"] else ""
        sal = f", {escape(cut(v['salary'], 30))}" if v["sal_min"] or v["sal_max"] else ""
        block += f"\n• <a href=\"{escape(v['url'])}\">{escape(cut(v['title'], 90))}</a>" + \
                 (f" ({escape(cut(v['company'], 50))})" if v["company"] else "") + sal + dl
        if len(cur) + len(block) > LIMIT:
            msgs.append(cur)
            cur = block.strip()
        else:
            cur += block
    return msgs + [cur]


# ═════ REPORT: Gündəlik, həftəlik, aylıq bazar hesabatı. Yalnız bazada olan rəqəmlər; az məlumat açıq yazılır. ═════
def bounds(kind: str, day: date) -> tuple[date, date, date, date]:
    """(başlanğıc, son, əvvəlki başlanğıc, əvvəlki son), hamısı daxil olmaqla."""
    if kind == "daily":
        return day, day, day - timedelta(1), day - timedelta(1)
    if kind == "weekly":                     # bitmiş həftə: B.e. – Bazar
        a = day - timedelta(days=day.weekday() + 7)
        return a, a + timedelta(6), a - timedelta(7), a - timedelta(1)
    b = day.replace(day=1) - timedelta(1)    # bitmiş ay
    a = b.replace(day=1)
    pb = a - timedelta(1)
    return a, b, pb.replace(day=1), pb


def rows(db, a, b):
    return db.q("SELECT * FROM vacancies WHERE counted_on BETWEEN ? AND ?", a.isoformat(), b.isoformat())


def _top(counter, n, total=None):
    out = []
    for k, c in counter.most_common(n):
        out.append(f"• {escape(k)}: {c}" + (f" ({round(100 * c / total)}%)" if total else ""))
    return "\n".join(out)


def avg_salary(rs):
    """Aralığın ortası; yalnız bir hədd yazılıbsa o. Yalnız AZN, yalnız açıqlanmış maaş."""
    vals = [(r["sal_min"] + r["sal_max"]) / 2 if r["sal_min"] and r["sal_max"] else r["sal_min"] or r["sal_max"] for r in rs
            if r["sal_min"] or r["sal_max"]]
    return (round(sum(vals) / len(vals)), len(vals)) if vals else (None, 0)


def _delta(now, old):
    d = now - old
    return f"{'+' if d > 0 else ''}{d}" if d else "dəyişməyib"


def build(db, kind: str, day: date) -> str:
    a, b, pa, pb = bounds(kind, day)
    rs, prev = rows(db, a, b), rows(db, pa, pb)
    name = {"daily": "Gündəlik", "weekly": "Həftəlik", "monthly": "Aylıq"}[kind]
    span = f"{a:%d.%m.%Y}" if a == b else f"{a:%d.%m.%Y} – {b:%d.%m.%Y}"
    active = db.q("SELECT count(*) FROM vacancies WHERE active=1")[0][0]
    out = [f"📊 <b>{name} HR bazarı hesabatı</b>\n{span}\n", f"🆕 Yeni vakansiya: <b>{len(rs)}</b>\n📂 Hazırda aktiv: <b>{active}</b>"]
    started = date.fromisoformat(db.meta("started_on") or day.isoformat())
    if not rs:
        return "\n".join(out + ["\nBu dövrdə yeni HR vakansiyası tapılmadı."])

    out.append("\n<b>Kateqoriyalar</b>\n" + _top(Counter(r["category"] for r in rs), 7))
    out.append("\n<b>Ən çox tələb olunan vəzifələr</b>\n" + _top(Counter(r["role"] for r in rs), 5))
    names = {}
    comp = Counter()
    for r in rs:
        if r["company"]:
            k = norm_company(r["company"]) or r["company"]
            names.setdefault(k, r["company"])
            comp[k] += 1
    if comp:
        out.append("\n<b>Ən çox işçi axtaran şirkətlər</b>\n" + _top(Counter({names[k]: c for k, c in comp.items()}), 5))
    m, n = avg_salary(rs)
    out.append(f"\n💵 <b>Orta açıqlanmış əməkhaqqı:</b> " + (f"{m} AZN ({len(rs)} elandan {n}-i maaş yazıb)" if n else "bu dövrdə maaş açıqlanmayıb"))
    if n and n < 5:
        out.append("<i>Nümunə azdır, bazar ortalaması kimi qəbul etməyin.</i>")

    full = [r for r in rs if len(r["text"] or "") > 200]
    if full:
        t = len(full)
        def cnt(table):
            return Counter(k for r in full for k in filters.found(table, r["text"]))
        out.append(f"\n<i>Aşağıdakılar tam mətni oxunan {t} elan üzrədir:</i>")
        for head, c, k in (("Bacarıqlar", cnt(filters.SKILLS), 6), ("Proqramlar", cnt(filters.PROGRAMS), 7), ("Dillər", cnt(filters.LANGS), 3)):
            if c:
                out.append(f"<b>{head}</b>\n{_top(c, k, t)}\n")
    ex = [r["exp_years"] for r in rs if r["exp_years"] is not None]
    if ex:
        g = Counter("tələb olunmur" if y == 0 else "1–2 il" if y < 3 else "3–4 il" if y < 5 else "5 il və çox" for y in ex)
        out.append(f"<b>Təcrübə tələbi</b> ({len(ex)} elanda yazılıb)\n" + _top(g, 4))

    out.append("\n<b>Əvvəlki dövrlə müqayisə</b>")
    if pa < started:
        out.append("Əvvəlki dövr üçün tam məlumat hələ yoxdur.")
    else:
        pm, pn = avg_salary(prev)
        out.append(f"• Yeni vakansiya: {_delta(len(rs), len(prev))} (əvvəl {len(prev)})")
        c1, c0 = Counter(r["category"] for r in rs), Counter(r["category"] for r in prev)
        ch = sorted(((c1[c] - c0[c], c) for c in set(c1) | set(c0) if c1[c] != c0[c]), key=lambda x: -abs(x[0]))[:3]
        out += [f"• {escape(c)}: {_delta(d, 0)}" for d, c in ch]
        if n >= 5 and pn >= 5:
            out.append(f"• Orta əməkhaqqı: {_delta(m, pm)} AZN")
    if kind != "daily" and a < started:
        out.append("\n<i>Bot bu dövrün ortasında işə düşüb, rəqəmlər tam deyil.</i>")
    return "\n".join(out)[:4000]


# ═════ APP: Bir dövrə: əmrlər → mənbələr → baza → göndəriş → hesabat. ═════
HELP = ("👋 <b>HR və Payroll vakansiya botu</b>\n\nHər saat açıq mənbələri yoxlayıb yeni elanları buraya göndərirəm.\n\n"
        "/vakansiyalar – aktiv elanların siyahısı\n/axtar payroll – söz üzrə axtarış\n"
        "/hesabat – son həftənin bazar hesabatı\n/linkedin – LinkedIn-də son elanların linkləri\n/menbeler – mənbələrin vəziyyəti\n\n"
        "<i>Əmrlərə cavab növbəti yoxlamada, yəni bir saata qədər gəlir.</i>")


def now():
    return datetime.now(config.BAKU)


# ───────── mənbələr ─────────
def from_post(lead) -> Vacancy:
    """Səhifəsi olmayan Telegram postu: yalnız postda açıq yazılanlar."""
    lines = lead.text.split("\n")
    v = Vacancy(url=lead.url, source=lead.source, title=lead.title, posted=lead.posted, text=lead.text, apply=lead.url)
    if m := _EMAIL.search(lead.text):
        v.apply = m[0]
    v.salary = next((cut(x, 80) for x in lines if parse_salary(x) != (None, None)), None)
    v.deadline = parse_date(next((x for x in lines if re.search(r"son (muraciet )?tarix|bitme tarix|deadline", fold(x))), None), lead.posted)
    v.location = next((cut(x, 80) for x in lines if len(x) < 80 and any(c in x for c in CITIES)), None)
    v.company = _label(lines, ["sirket", "company", "isegoturen"])
    v.duties, v.requirements = _section(lines, _DUTY, [_REQ, _END]), _section(lines, _REQ, [_DUTY, _END])
    v.experience = next((cut(x, 100) for x in lines if "tecrube" in fold(x) and re.search(r"\d+ ?\+? ?il", fold(x))), None)
    return v


def handle_lead(db, fetch, lead, t) -> str:
    """Bir elanı açır, yoxlayır, bazaya yazır. Şəbəkə xətası yuxarı ötürülür və növbəti dövrədə yenidən yoxlanır."""
    d = t.date()
    if lead.url.startswith("https://t.me/"):
        v = from_post(lead)
    else:
        try:
            html, final = fetch.get(lead.url)
        except FetchError as e:
            if e.status in (404, 410):
                db.mark_seen(lead.url, "silinib", d)
                return "bitib"
            raise
        url = canonical(final)
        if url != lead.url:                              # qısa link (buff.ly) açıldı
            if db.is_seen(url):
                db.mark_seen(lead.url, "təkrar", d)
                return "təkrar"
            db.mark_seen(lead.url, "yönləndirmə", d)
        v = parse_detail(html, url, lead.source, d)
        if not v.title and config.USE_PLAYWRIGHT:
            v = parse_detail(fetch.render(final), url, lead.source, d)
        v.title = v.title or lead.title
        v.posted = v.posted or lead.posted
        v.company = v.company or lead.company
    how = filters.title_match(v.title)
    if how != "yes" and filters.body_score("\n".join(filter(None, (v.duties, v.requirements))) or v.text) < 3:
        db.mark_seen(v.url, "HR deyil", d)
        return "uyğun deyil"
    if v.expired or (v.deadline and v.deadline < d) or (not v.deadline and v.posted and (d - v.posted).days > config.NO_DEADLINE_DAYS):
        db.mark_seen(v.url, "vaxtı bitib", d)
        return "bitib"
    return db.add(v, t)


def collect(db, fetch, t, only=None) -> dict:
    stats = {}
    for name, fn in SOURCES.items():
        if only and name != only:
            continue
        total = new = opened = maybe = errors = 0
        err = ""
        try:
            leads, urls = [], set()
            for ld in fn(fetch, db):
                ld.url = ld.url if "buff.ly" in ld.url else canonical(ld.url)
                total += 1
                if ld.url not in urls:
                    urls.add(ld.url)
                    leads.append(ld)
            for ld in leads:
                how = filters.title_match(ld.title)
                if ld.url.startswith("https://t.me/") and how != "yes" and filters.body_score(ld.text) >= 3:
                    how = "yes"
                if how == "no" or ld.inactive or db.is_seen(ld.url):
                    continue
                if how == "maybe":
                    if maybe >= config.MAYBE_PER_SOURCE:
                        continue
                    maybe += 1
                elif opened >= config.DETAILS_PER_SOURCE:
                    continue
                else:
                    opened += 1
                try:
                    new += handle_lead(db, fetch, ld, t) == "new"
                except FetchError as e:
                    errors, err = errors + 1, str(e)
                except Exception as e:                    # pozulmuş bir elan qalanlarını dayandırmasın
                    log.exception("elan xətası: %s", ld.url)
                    db.mark_seen(ld.url, "oxunmadı", t.date())
                    errors, err = errors + 1, type(e).__name__
            ok = total > 0 and not (errors and errors == opened + maybe)
            note = err if errors else "" if total else "səhifə açıldı, amma elan tapılmadı (sayt dəyişmiş ola bilər)"
        except FetchError as e:
            ok, note = False, str(e)
        except Exception as e:
            log.exception("mənbə xətası: %s", name)
            ok, note = False, f"{type(e).__name__}"
        db.source_status(name, ok, note, total, t)
        stats[name] = dict(ok=ok, tapildi=total, yeni=new, qeyd=note)
        log.info("%-20s %s tapıldı=%d açıldı=%d yeni=%d %s", name, "OK " if ok else "XƏTA", total, opened + maybe, new, note)
    return stats


def recheck(db, fetch, t, n=8):
    """Aktiv elanlardan bir neçəsini yenidən açır: silinib və ya bağlanıbsa, aktiv siyahıdan çıxarır."""
    d = t.date().isoformat()
    for r in db.q("SELECT id,url,source FROM vacancies WHERE active=1 AND checked<? AND url NOT LIKE 'https://t.me/%' ORDER BY checked LIMIT ?", d, n):
        gone = False
        try:
            html, _ = fetch.get(r["url"])
            gone = parse_detail(html, r["url"], r["source"], t.date()).expired
        except FetchError as e:
            gone = e.status in (404, 410)
        db.run("UPDATE vacancies SET checked=?, active=? WHERE id=?", d, 0 if gone else 1, r["id"])


# ───────── Telegram ─────────
def chat_id(db):
    return config.CHAT_ID or db.meta("chat_id")


def active_rows(db, word=""):
    order = " ".join(f"WHEN '{c}' THEN {i}" for i, c in enumerate(filters.CATEGORIES))
    rs = db.q(f"SELECT * FROM vacancies WHERE active=1 ORDER BY CASE category {order} END, coalesce(posted,first_seen) DESC, id DESC")
    w = fold(word)
    return [r for r in rs if w in fold(" ".join(filter(None, (r["title"], r["company"], r["category"], r["role"], r["location"], r["requirements"]))))] if w else rs


def sources_text(db):
    out = ["<b>🔎 Mənbələr</b>\n"]
    for r in db.q("SELECT * FROM sources ORDER BY ok DESC, name"):
        out.append(f"{'✅' if r['ok'] else '❌'} {escape(r['name'])}: {r['leads']} elan baxıldı" + (f" ({escape(r['note'])})" if r["note"] else ""))
    return "\n".join(out + ["\n<b>Avtomatik oxunmayanlar</b>"] + [f"⛔️ {escape(k)}: {escape(v)}" for k, v in config.UNAVAILABLE.items()])


def linkedin_text():
    out = ["<b>💼 LinkedIn: HR elanları, Azərbaycan</b>\n"]
    for q in config.LINKEDIN_SEARCHES:
        def u(sec):
            return escape("https://www.linkedin.com/jobs/search/?" + urlencode(
                dict(keywords=q, location=config.LINKEDIN_LOCATION, f_TPR=f"r{sec}", sortBy="DD")))
        out.append(f'• {escape(q)}: <a href="{u(86400)}">son 24 saat</a> | <a href="{u(604800)}">son həftə</a>')
    return "\n".join(out + ["\n<i>Linki açanda LinkedIn həmin axtarışı göstərir. Boş ola bilər: o gün elan olmayıb deməkdir.</i>"])


def send_linkedin(tg, db, t):
    chat, d = chat_id(db), t.date().isoformat()
    if chat and t.hour >= config.LINKEDIN_HOUR and db.meta("linkedin_day") != d:
        if tg.send(chat, linkedin_text(), silent=True).get("ok"):
            db.set_meta("linkedin_day", d)


def send_list(tg, db, chat, word="", reply_to=None):
    rs = active_rows(db, word)
    if not rs:
        return tg.send(chat, f"«{escape(word)}» üzrə aktiv elan yoxdur." if word else "Hələ aktiv elan yoxdur.", reply_to=reply_to)
    head = f"🔍 «{escape(word)}»: {len(rs)} aktiv elan" if word else f"📂 <b>Aktiv HR vakansiyaları: {len(rs)}</b>"
    msgs = list_messages(rs, head)
    for m in msgs[:3]:
        tg.send(chat, m, silent=True, reply_to=reply_to)
        time.sleep(1)


def command(tg, db, msg, t):
    m = re.match(r"/(\w+)(?:@(\w+))?\s*(.*)", msg.get("text") or "", re.S)
    if not m or (m[2] and m[2].lower() != (db.meta("username") or "").lower()):
        return
    cmd, arg, chat, mid = m[1].lower(), cut(m[3], 40), msg["chat"]["id"], msg["message_id"]
    if cmd in ("start", "help", "komek"):
        tg.send(chat, HELP, reply_to=mid)
    elif cmd == "vakansiyalar":
        send_list(tg, db, chat, reply_to=mid)
    elif cmd == "axtar":
        send_list(tg, db, chat, arg, mid) if arg else tg.send(chat, "Nə axtarım? Məsələn: /axtar payroll", reply_to=mid)
    elif cmd == "hesabat":
        tg.send(chat, report.build(db, "weekly", t.date() + timedelta(days=7 - t.weekday())), reply_to=mid)
    elif cmd == "linkedin":
        tg.send(chat, linkedin_text(), reply_to=mid)
    elif cmd == "menbeler":
        tg.send(chat, sources_text(db), reply_to=mid)


def updates(tg, db, t, wait=0):
    """Gözləyən əmrləri oxuyur. Bot qrupa əlavə olunanda həmin qrupu yadda saxlayır (yalnız birincisini)."""
    if not db.meta("username"):
        me = tg.call("getMe")
        if not me.get("ok"):
            raise SystemExit("BOT_TOKEN səhvdir və ya Telegram cavab vermir: " + str(me.get("description")))
        db.set_meta("username", me["result"]["username"])
        tg.call("setMyCommands", commands=[
            dict(command="vakansiyalar", description="Aktiv elanlar"), dict(command="axtar", description="Söz üzrə axtarış"),
            dict(command="hesabat", description="Bazar hesabatı"), dict(command="linkedin", description="LinkedIn-də son elanlar"), dict(command="menbeler", description="Mənbələrin vəziyyəti"),
            dict(command="komek", description="Kömək")])
    r = tg.call("getUpdates", offset=int(db.meta("offset", "0")), timeout=wait, allowed_updates=["message", "my_chat_member"])
    if not r.get("ok"):
        return
    answered = 0
    for u in r["result"]:
        db.set_meta("offset", u["update_id"] + 1)          # əvvəlcə qeyd: səhv mesaj sonsuz təkrarlanmasın
        try:
            ev, msg = u.get("my_chat_member"), u.get("message") or {}
            chat = (ev or msg).get("chat") or {}
            joined = ev and ev["new_chat_member"]["status"] in ("member", "administrator")
            if chat.get("type") in ("group", "supergroup") and not chat_id(db) and (joined or msg):
                db.set_meta("chat_id", chat["id"])
                db.set_meta("welcome", "1")
                tg.send(chat["id"], HELP)
            if msg.get("migrate_to_chat_id") and str(chat.get("id")) == db.meta("chat_id"):
                db.set_meta("chat_id", msg["migrate_to_chat_id"])
            if answered < 15 and (chat.get("type") == "private" or str(chat.get("id")) == str(chat_id(db))) and (msg.get("text") or "").startswith("/"):
                command(tg, db, msg, t)
                answered += 1
        except Exception:
            log.exception("əmr xətası")


def post_new(tg, db, t):
    chat = chat_id(db)
    if not chat:
        log.warning("Bot hələ qrupa əlavə olunmayıb, elanlar bazada gözləyir")
        return 0
    if db.meta("welcome") == "1" and active_rows(db):
        send_list(tg, db, chat)
        db.set_meta("welcome", "0")
    silent = t.hour >= config.QUIET[0] or t.hour < config.QUIET[1]
    n = 0
    for v in db.q("SELECT * FROM vacancies WHERE sent=0 AND active=1 ORDER BY coalesce(posted,first_seen), id LIMIT ?", config.POSTS_PER_RUN):
        r = tg.send(chat, card(v), silent=silent, button=("Elana bax / Müraciət et", link_of(v)))
        if new := (r.get("parameters") or {}).get("migrate_to_chat_id"):
            db.set_meta("chat_id", new)
            chat = new
            r = tg.send(chat, card(v), silent=silent, button=("Elana bax / Müraciət et", link_of(v)))
        if not r.get("ok"):
            log.warning("göndərilmədi: %s", r.get("description"))
            break
        db.run("UPDATE vacancies SET sent=1 WHERE id=?", v["id"])
        n += 1
        time.sleep(3)                                       # Telegram: qrupa dəqiqədə 20 mesaj
    return n


def send_reports(tg, db, t):
    chat, d = chat_id(db), t.date()
    if not chat:
        return
    due = []
    if t.hour >= config.DAILY_HOUR:
        due.append(("daily", d.isoformat()))
    if t.hour >= config.PERIOD_HOUR and d.weekday() == 0:
        due.append(("weekly", d.isoformat()))
    if t.hour >= config.PERIOD_HOUR and d.day == 1:
        due.append(("monthly", d.isoformat()))
    started = db.meta("started_on")
    for kind, key in due:
        if db.meta("report_" + kind) == key or report.bounds(kind, d)[1].isoformat() < started:
            continue
        if tg.send(chat, report.build(db, kind, d), silent=True).get("ok"):
            db.set_meta("report_" + kind, key)


def cycle(db=None, tg=None, fetch=None, t=None):
    db, tg, fetch, t = db or DB(), tg or Telegram(), fetch or Fetcher(), t or now()
    if not db.meta("started_on"):
        db.set_meta("started_on", t.date().isoformat())
    updates(tg, db, t)
    stats = collect(db, fetch, t)
    recheck(db, fetch, t)
    gone = db.expire(t.date())
    sent = post_new(tg, db, t)
    send_linkedin(tg, db, t)
    send_reports(tg, db, t)
    updates(tg, db, t)
    log.info("Bitdi: yeni=%d göndərildi=%d vaxtı bitdi=%d", sum(s["yeni"] for s in stats.values()), sent, gone)
    return stats


def check_sources():
    """Telegram-sız yoxlama: hər mənbə açılırmı, neçə elan görünür."""
    db = DB(":memory:")
    db.set_meta("started_on", now().date().isoformat())
    collect(db, Fetcher(), now())
    for r in active_rows(db):
        print(f"\n[{r['category']}] {r['title']} | {r['company']} | {r['salary']} | son tarix: {day(r['deadline'])} | {r['source']}\n  {r['url']}")


def serve():
    """Öz serverinizdə: əmrlərə dərhal cavab, axtarış hər 60 dəqiqədən bir."""
    db, tg, last = DB(), Telegram(), 0.0
    while True:
        try:
            if time.time() - last >= 3600:
                last = time.time()
                cycle(db, tg)
            updates(tg, db, now(), wait=50)
        except KeyboardInterrupt:
            return
        except Exception:
            log.exception("dövrə xətası")
            time.sleep(30)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "yoxla":
        app.check_sources()
    elif not config.BOT_TOKEN:
        sys.exit("BOT_TOKEN tapılmadı. GitHub-da: Settings > Secrets and variables > Actions > New repository secret")
    elif mode == "server":
        app.serve()
    else:
        app.cycle()
