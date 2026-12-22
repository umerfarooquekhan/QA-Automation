"""explorer/safety.py - things the agent must never click or generate steps for.

Used by the test case generator now and by the crawler (Step 6) later.
"""
from __future__ import annotations

import re

DESTRUCTIVE_RE = re.compile(
    r"\b(delete|remove|destroy|erase|reset|deactivate|disable account|cancel subscription|sign ?off|log ?off|"
    r"unsubscribe|log ?out|sign ?out|purchase|buy now|place order|confirm order|checkout|"
    # "Pay" / "Pay now" / "Pay $20" / "Pay invoice" move money; "Pay Grades", "Payroll", "Pay Frequency" are menus
    r"^\s*pay\s*$|pay (now|securely|online|the )|pay (invoice|bill|order|balance)|pay\s*[$€£¥₹\d]|"
    r"refund|transfer funds|send money|publish|revoke|"
    # more ways shops and admin apps word the same things
    r"^\s*buy\s*$|buy (it|this|the|\d)|place (your|my|the) order|submit (your |my |the )?order|complete (your |my |the )?(order|purchase)|"
    r"confirm (and|&) pay|pay with|book now|cancel (my |your |the )?(order|booking|account|membership|plan)|"
    r"close (my |your |the )?account|empty (the |my )?(cart|basket|trash|bin)|terminate|withdraw|wipe|purge|uninstall)\b",
    re.IGNORECASE,
)

# The same actions in other languages (label of a button or link, any letter case). A site in Spanish or German
# has "Eliminar" / "Löschen" where an English one has "Delete": without these the agent would click them.
_OTHER_LANGUAGES_RE = re.compile(
    r"(?<!\w)("
    # Spanish / Portuguese
    r"eliminar|borrar|suprimir|quitar|excluir|apagar|remover|cerrar sesi[oó]n|terminar sess[aã]o|encerrar sess[aã]o|"
    r"salir|sair|desconectar(se)?|pagar( ahora| agora)?|comprar( ahora| agora)?|finalizar (compra|pedido)|"
    r"realizar pedido|restablecer|redefinir|publicar|cancelar (suscripci[oó]n|assinatura|pedido)|darse de baja|"
    # German / Dutch
    r"l[oö]schen|entfernen|abmelden|ausloggen|bezahlen|zahlungspflichtig bestellen|jetzt kaufen|kaufen|"
    r"zur[uü]cksetzen|ver[oö]ffentlichen|k[uü]ndigen|verwijderen|uitloggen|afmelden|betalen|kopen|bestelling plaatsen|"
    # French / Italian
    r"supprimer|effacer|retirer|d[eé]connexion|se d[eé]connecter|payer|acheter|commander|r[eé]initialiser|publier|"
    r"se d[eé]sabonner|r[eé]silier|elimina(re)?|cancella(re)?|rimuovi|rimuovere|esci|disconnetti|paga(re)?( ora)?|"
    r"acquista(re)?|ripristina|pubblica(re)?|"
    # Turkish
    r"sil|kald[ıi]r|[cç][ıi]k[ıi][sş] yap|oturumu kapat|[oö]de|sat[ıi]n al|s[ıi]f[ıi]rla|yay[ıi]nla|"
    # Arabic / Urdu
    r"حذف|مسح|إزالة|تسجيل الخروج|خروج|ادفع|الدفع|شراء|اشتر|إعادة تعيين|نشر|حذف کریں|مٹائیں|لاگ آؤٹ|ادائیگی کریں|خریدیں"
    r")(?!\w)",
    re.IGNORECASE,
)
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def is_destructive(text: str | None) -> bool:
    """True if a button/link label suggests deleting data, paying, or logging out."""
    if not text:
        return False
    text = _CAMEL_RE.sub(" ", text)                # deleteBtn -> "delete Btn", doLogout -> "do Logout"
    text = re.sub(r"[_\-.]+", " ", text)           # logout_sidebar_link -> "logout sidebar link"
    return bool(DESTRUCTIVE_RE.search(text) or _OTHER_LANGUAGES_RE.search(text))


# A LINK only opens a page: "Transfer Funds", "Pay Bills", "Checkout" open the form where that happens, and the
# crawler never submits a form. Only what a plain visit can already do stays blocked for links: log out, delete ...
_LINK_DANGER_RE = re.compile(
    r"\b(delete|remove|destroy|erase|reset|deactivate|disable account|cancel subscription|sign ?off|log ?off|"
    r"unsubscribe|log ?out|sign ?out|revoke)\b",
    re.IGNORECASE,
)


# Visiting is enough to do these (log out, delete, unsubscribe) - in other languages. Money words are left out
# on purpose, as in English: a "Pagar" LINK only opens the page where paying happens.
_LINK_OTHER_LANGUAGES_RE = re.compile(
    r"(?<!\w)(eliminar|borrar|suprimir|excluir|apagar|cerrar sesi[oó]n|terminar sess[aã]o|encerrar sess[aã]o|salir|sair|"
    r"desconectar(se)?|darse de baja|l[oö]schen|abmelden|ausloggen|k[uü]ndigen|verwijderen|uitloggen|afmelden|"
    r"supprimer|effacer|d[eé]connexion|se d[eé]connecter|se d[eé]sabonner|elimina(re)?|cancella(re)?|esci|disconnetti|"
    r"sil|[cç][ıi]k[ıi][sş] yap|oturumu kapat|حذف|تسجيل الخروج|خروج|حذف کریں|لاگ آؤٹ)(?!\w)",
    re.IGNORECASE,
)


def is_destructive_link(text: str | None) -> bool:
    """True if visiting a link with this label can itself change something (log out, delete, unsubscribe ...)."""
    if not text:
        return False
    text = re.sub(r"[_\-.]+", " ", _CAMEL_RE.sub(" ", text))
    return bool(_LINK_DANGER_RE.search(text) or _LINK_OTHER_LANGUAGES_RE.search(text))


_URL_DANGER = {"logout", "signout", "logoff", "signoff", "delete", "remove", "destroy", "unsubscribe", "deactivate"}
_URL_TOKEN_RE = re.compile(r"[^a-z0-9]+")


def _url_tokens(part: str) -> list[str]:
    """'users/sign_out' -> ['users', 'signout'] ; 'doLogout' -> ['do', 'logout'] ; 'deleteAccount' -> ['delete', 'account']"""
    part = _CAMEL_RE.sub("-", part or "").lower()
    part = re.sub(r"(log|sign)[-_]?(out|off)", r"\1\2", part)          # log-out, sign_out, log_off -> one word
    return [t for t in _URL_TOKEN_RE.split(part) if t]


def is_destructive_url(path: str | None, query: str | None = None) -> bool:
    """True if a URL looks like a logout/delete ENDPOINT (never visited by the crawler).

    path:  a short segment that names the action: /logout, /users/sign_out, /doLogout, /account/delete-account.
           A long slug is an article about it, not the action: /blog/how-to-delete-your-account is visited.
    query: an action in the parameters: ?action=logout, ?delete=5, ?do=remove&id=3."""
    for segment in (path or "").split("/"):
        tokens = _url_tokens(segment.rsplit(".", 1)[0] if "." in segment else segment)
        if len(tokens) <= 3 and _URL_DANGER.intersection(tokens):
            return True
    for pair in (query or "").split("&"):
        name, _, value = pair.partition("=")
        if _URL_DANGER.intersection(_url_tokens(name)) or (len(_url_tokens(value)) <= 2 and _URL_DANGER.intersection(_url_tokens(value))):
            return True
    return False


def never_click_reason(label: str | None, never_click: list[str] | tuple[str, ...] = ()) -> str | None:
    """Why a control with this label must not be clicked, or None. One rule for exploring, for writing tests
    and for RUNNING them: the built-in list (delete, pay, log out ...) plus the words the user added for this
    site. A user's word matches as whole words, in any letter case ("Archive" stops "Archive all", not "Archived")."""
    if not label:
        return None
    if is_destructive(label):
        return "it deletes, pays, publishes or logs out"
    flat = " " + re.sub(r"[^\w]+", " ", label, flags=re.UNICODE).strip().casefold() + " "
    for word in never_click or ():
        w = re.sub(r"[^\w]+", " ", word or "", flags=re.UNICODE).strip().casefold()
        if w and f" {w} " in flat:
            return f"'{word}' is on the never-click list of this site"
    return None
