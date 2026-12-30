"""Einen SEPA-Auftrag über eine offene FinTS-Anmeldung einreichen, samt Empfängerprüfung (Verification of Payee, VOP).

python-fints 5.0.1 kann das nur für Banken, die das Ergebnis der Prüfung direkt mitschicken, und wählt das SEPA-Format nach der allgemeinen
Liste der Bank. Deshalb baut und liest dieses Modul die Nachrichten selbst; Anmeldung, TAN und Verschlüsselung bleiben bei python-fints.

- Format: zuerst, was die Bank für genau diesen Auftrag nennt (HICCSS …), dann die allgemeine Liste (HISPAS). comdirect nennt für
  Überweisungen nur pain.001.003.03 und lehnt pain.001.001.09 mit „9110 Technischer Fehler“ ab, obwohl es in der allgemeinen Liste steht.
- Prüfung: Gesteuert wird nach den Antwortcodes. 3945 = ohne Bestätigung keine Freigabe, 3090 = Ergebnis mit Abweichung,
  3091 = keine Bestätigung nötig. Das Ergebnis steht in HIVPP direkt, in einem Prüfbericht (pain.002) oder muss nachgefragt werden.
- Bestätigt ist ein Auftrag nur mit 0xxx zum Auftrag oder zur Freigabe; Codes zur Prüfung selbst (HKVPP/HKVPA) zählen nicht.
"""
import logging
import re
import time
import types
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from fints.client import FinTS3PinTanClient, NeedTANResponse
from fints.fields import DataElementField, DataElementGroupField
from fints.formals import KTI1
from fints.segments.auth import HKVPA1, HKVPP1, PSRD1
from fints.segments.base import FinTS3Segment
from fints.segments.transfer import HKCCS1, HKIPZ1

log = logging.getLogger("ausgaben.fints")
URN = "urn:iso:std:iso:20022:tech:xsd:"
FORMATE = ("pain.001.001.09", "pain.001.001.03", "pain.001.003.03")  # Reihenfolge der Wahl
PRUEFDAUER = 60   # Sekunden, die auf das Ergebnis der Empfängerprüfung gewartet wird
ALLGEMEIN = {"9000", "9010", "9050", "9800"}  # sagen nach der Freigabe nichts darüber, ob der Auftrag ausgeführt wurde


class HKCUM1(FinTS3Segment):
    """SEPA-Umbuchung auf ein eigenes Konto derselben Bank, version 1"""
    account = DataElementGroupField(type=KTI1, _d="Kontoverbindung international")
    sepa_descriptor = DataElementField(type='an', max_length=256, _d="SEPA Descriptor")
    sepa_pain_message = DataElementField(type='bin', _d="SEPA pain message")


SEGMENTE = {"HKCCS": HKCCS1, "HKIPZ": HKIPZ1, "HKCUM": HKCUM1}


class NichtMoeglich(Exception):
    """Vor dem Absenden: Die Bank bietet den Auftrag nicht an."""


def _texte(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, (list, tuple)):
        for y in x:
            yield from _texte(y)


def bietet(f, art):
    return f.bpd.find_segment_highest_version(f"HI{art[2:]}S", [1]) is not None


def formate(f, art):
    """SEPA-Formate, die die Bank für diesen Auftrag nennt; nennt sie dort keine, die der allgemeinen Liste."""
    def lesen(typ):
        erg = []
        for s in f.bpd.find_segments(typ):
            roh = list(_texte(getattr(s, "_additional_data", None) or []))
            roh += [str(x) for x in getattr(getattr(s, "parameter", None), "supported_sepa_formats", None) or []]
            erg += [t for t in roh if "pain.001." in t]
        return erg
    return lesen(f"HI{art[2:]}S") or lesen("HISPAS")


def format_waehlen(f, art):
    """(Format, Kennung für die Bank). Nennt die Bank nichts, gilt das aktuelle Format."""
    liste = formate(f, art)
    if not liste:
        return FORMATE[0], URN + FORMATE[0]
    for form in FORMATE:
        passend = [t for t in liste if form in t]
        if passend:
            return form, next((t for t in passend if t == URN + form), None) or \
                (URN + form if any(t.startswith(URN) for t in passend) else passend[0])
    raise NichtMoeglich("Die Bank verlangt ein SEPA-Format, das diese App nicht kennt")


def nachricht(form, konto, a, absender, echtzeit):
    """pain.001-Nachricht mit einer Zahlung, gegen das SEPA-Schema geprüft."""
    from sepaxml import SepaTransfer
    basis = "pain.001.001.03" if form == "pain.001.003.03" else form  # deutsche Fassung: gleicher Aufbau, eigener Namensraum
    s = SepaTransfer({"name": absender, "IBAN": konto.iban, "BIC": konto.bic, "batch": False, "currency": "EUR"}, basis)
    s.add_payment({"name": a["name"], "IBAN": a["iban"], "amount": int(Decimal(a["betrag"]) * 100), "description": a["zweck"],
                   "execution_date": date(1999, 1, 1), "endtoend_id": "NOTPROVIDED"})  # 1999-01-01 = sofort
    xml = s.export().decode()
    if echtzeit:
        xml = xml.replace("</SvcLvl>", "</SvcLvl><LclInstrm><Cd>INST</Cd></LclInstrm>", 1)
    return xml.replace(URN + basis, URN + form)


class Einreichung:
    """Ablauf: `start()` → bei `frage` entscheidet der Nutzer → `bestaetigen()` → bei `tan` die Freigabe holen → `ergebnis()`."""

    def __init__(self, f, konto, auftrag, absender, art):
        if not bietet(f, art):
            raise NichtMoeglich("Diese Bank bietet das über FinTS nicht an")
        self.f, self.art = f, art
        self.format, kennung = format_waehlen(f, art)
        log.info("Auftrag %s mit %s, Formate laut Bank: %s", art, self.format, ", ".join(t.rsplit(":", 1)[-1] for t in formate(f, art)) or "keine Angabe")
        self.xml = nachricht(self.format, konto, auftrag, absender, art == "HKIPZ")
        self.name = auftrag["name"]
        self.auftrag = SEGMENTE[art](account=KTI1.from_sepa_account(konto), sepa_descriptor=kennung, sepa_pain_message=self.xml.encode())
        self.bericht = f._find_vop_format_for_segment(self.auftrag)
        self.tan = None      # NeedTANResponse: Freigabe holen
        self.frage = None    # {"ergebnis", "name", "grund"}: Name passt nicht (sicher) zur IBAN
        self.vop_id = None
        self.codes = []      # [(Segment, Code, Text)] der letzten Antwort
        self.freigegeben = False
        self.offen = None    # Freigabe, die schon vor der Antwort des Nutzers vorliegt (3091)
        self.letzte = None   # letzte Antwort der Bank, auch wenn python-fints daran scheitert; None = seit dem Senden keine
        self._schluss = None
        # python-fints ruft nach der Freigabe _continue_sepa_transfer auf (dem Namen nach): dort die ganze Antwort lesen
        ich = self

        def _continue_sepa_transfer(self, command_seg, response):
            ich.freigegeben = True
            ich._lesen(response, {})
            return ich
        f._continue_sepa_transfer = types.MethodType(_continue_sepa_transfer, f)
        antwort, tan_senden = f.process_response_message, f.send_tan

        def process_response_message(dialog, message, *a, **k):
            ich.letzte = message
            return antwort(dialog, message, *a, **k)

        def send_tan(*a):
            ich.letzte, ich.freigegeben = None, True
            return tan_senden(*a)
        f.process_response_message, f.send_tan = process_response_message, send_tan

    # ---- Nachrichten
    def _senden(self, *segmente):
        self.letzte = None
        with self.f._get_dialog() as dialog:
            r = dialog.send(*segmente)
        self._lesen(r, {s.header.number: s.header.type for s in segmente})
        return r

    def _lesen(self, r, gesendet):
        self.codes = []
        for s in r.find_segments("HIRMG"):
            self.codes += [("", str(x.code), str(x.text or "")) for x in s.responses]
        for s in r.find_segments("HIRMS"):
            typ = gesendet.get(s.header.reference, "?")
            self.codes += [(typ, str(x.code), str(x.text or "")) for x in s.responses]
        # Für die Fehlersuche: nur Codes, nie Empfänger, IBAN oder Betrag
        log.info("Auftrag %s, Format %s: %s", self.art, self.format, " ".join(f"{t or 'Nachricht'}:{c}" for t, c, _ in self.codes))

    def _hat(self, *codes):
        return any(c in codes for _, c, _ in self.codes)

    def _fehler(self):
        return any(c.startswith("9") for _, c, _ in self.codes)

    def _einreichen(self, vorweg):
        """[Prüfung bzw. Bestätigung] + Auftrag + Freigabeanforderung"""
        verfahren = self.f.get_current_tan_mechanism() not in (None, "999")
        tan = [self.f._get_tan_segment(self.auftrag, "4")] if verfahren and (vorweg or self.f._need_twostep_tan_for_segment(self.auftrag)) else []
        return self._senden(*vorweg, self.auftrag, *tan)

    def _freigabe(self, r, mit_bestaetigung=False):
        """NeedTANResponse, wenn die Bank eine Freigabe verlangt. Der Code steht je nach Bank bei HKTAN oder beim Auftrag."""
        hitan = r.find_segment_first("HITAN")
        if self._fehler() or not hitan or not self._hat("0030", "3955"):
            return None
        # python-fints schickt HKVPA mit der TAN mit, wenn hier ein „passt“ steht
        vop = SimpleNamespace(vop_id=self.vop_id, vop_single_result=SimpleNamespace(result="RCVC")) if mit_bestaetigung else None
        return NeedTANResponse(self.auftrag, hitan, "_continue_sepa_transfer", self.f.is_challenge_structured(), self._hat("3955"), vop)

    # ---- Ablauf
    def start(self):
        if not self.bericht:
            self.tan = self._freigabe(self._einreichen([]))
            return
        r = self._einreichen([HKVPP1(supported_reports=PSRD1(psrd=[self.bericht]))])
        vop, nachgefragt = r.find_segment_first("HIVPP"), False
        ende = time.monotonic() + PRUEFDAUER
        while vop is not None and not self._fehler() and vop.polling_id and not vop.vop_id and self._pruefergebnis(vop) in ("", "PDNG"):
            warten = min(max(int(vop.wait_for_seconds or 2), 1), 10)
            if time.monotonic() + warten > ende:
                self._schluss = ("abgelehnt", "Die Bank ist mit der Prüfung des Empfängers nicht fertig geworden. Es wurde nichts überwiesen, bitte später noch einmal.")
                return
            time.sleep(warten)
            punkt = next((x.parameters[0] for s in r.find_segments("HIRMS") for x in s.responses if x.code == "3040" and x.parameters), None)
            r = self._senden(HKVPP1(supported_reports=PSRD1(psrd=[self.bericht]), polling_id=vop.polling_id, aufsetzpunkt=punkt))
            vop, nachgefragt = r.find_segment_first("HIVPP"), True
        if self._fehler():
            return
        ergebnis = self._pruefergebnis(vop) if vop is not None else ""
        self.vop_id = (vop.vop_id if vop is not None else None) or None
        # Eine Abweichung meldet die Bank immer mit 3945 und 3090; ohne diese Codes und ohne Ergebnis gibt es nichts zu fragen
        if ergebnis == "RCVC" or (not ergebnis and not self._hat("3945", "3090")):
            if nachgefragt or self._hat("3945"):  # passt, aber die Bank will es noch einmal ausdrücklich
                self.bestaetigen()
            else:
                self.tan = self._freigabe(r, mit_bestaetigung=bool(self.vop_id) and not self._hat("3091"))
            return
        if self._hat("3091") and not self._hat("3945") and not nachgefragt:  # Auftrag liegt der Bank schon vor: nie ein zweites Mal schicken
            self.offen = self._freigabe(r)
            if self.offen is None:
                return
        elif not self.vop_id:
            return self._nicht_bestaetigt()
        self.frage = {"ergebnis": ergebnis, **self._abweichung(vop)}

    def bestaetigen(self):
        """HKVPA + Auftrag + HKTAN: Überweisung trotz (oder mit) Ergebnis der Prüfung freigeben lassen."""
        self.frage = None
        if self.offen is not None:
            self.tan, self.offen = self.offen, None
        elif self.vop_id:
            self.tan = self._freigabe(self._einreichen([HKVPA1(vop_id=self.vop_id)]))
        else:
            self._nicht_bestaetigt()

    def _nicht_bestaetigt(self):
        self._schluss = ("abgelehnt", "Die Bank hat den Auftrag ohne bestätigte Empfängerprüfung nicht angenommen. Es wurde nichts überwiesen.")

    # ---- Auswerten
    @staticmethod
    def _bericht(vop):
        roh = getattr(vop, "payment_status_report", None)
        return roh.decode("utf-8", "replace") if isinstance(roh, bytes) else str(roh or "")

    def _pruefergebnis(self, vop):
        """RCVC passt, RVMC ähnlich, RVNM passt nicht, RVNA nicht prüfbar, PDNG läuft noch; bei mehreren zählt das schlechteste."""
        text = f"{getattr(getattr(vop, 'vop_single_result', None), 'result', None) or ''} {self._bericht(vop)}"
        return next((c for c in ("RVNM", "RVMC", "RVNA", "PDNG", "RCVC") if c in text), "")

    def _abweichung(self, vop):
        """Name laut Empfängerbank und Begründung, aus HIVPP oder dem Prüfbericht."""
        e = getattr(vop, "vop_single_result", None)
        name, grund = str(getattr(e, "close_match_name", None) or ""), str(getattr(e, "na_reason", None) or "")
        if not name:
            from html import unescape
            bericht = re.sub(r"<(/?)\w+:", r"<\1", self._bericht(vop))
            teil = (re.search(r"<TxInfAndSts>.*?</TxInfAndSts>", bericht, re.S) or [""])[0]
            namen = [unescape(n).strip() for n in re.findall(r"<Cdtr>.*?<Nm>([^<]+)</Nm>", teil, re.S)]
            name = next((n for n in namen if n.lower() != self.name.lower()), "")
            if not name:
                name = next((unescape(t).strip() for t in re.findall(r"<AddtlInf>([^<]+)</AddtlInf>", teil)), "")
        return {"name": name[:140], "grund": grund[:200]}

    def ergebnis(self):
        """(status, text): ok, abgelehnt oder unklar."""
        if self._schluss:
            return self._schluss
        fehler = [(t, c, x) for t, c, x in self.codes if c.startswith("9")]
        bestaetigt = any(c.startswith("0") and c != "0030" and t not in ("", "HKVPP", "HKVPA") for t, c, _ in self.codes)
        if fehler:
            text = "; ".join(dict.fromkeys(f"{c} {x}".strip() for _, c, x in fehler))[:300]
            if bestaetigt or (self.freigegeben and all(c in ALLGEMEIN for _, c, _ in fehler)):
                return "unklar", f"Die Bank meldet nach der Freigabe einen Fehler: {text}. "
            return "abgelehnt", f"Die Bank hat den Auftrag nicht ausgeführt: {text}"
        if self._hat("3945"):
            self._nicht_bestaetigt()
            return self._schluss
        if bestaetigt or (self._hat("3076") and not self._hat("0030", "3955")):  # 3076: keine Freigabe nötig, direkt angenommen
            return "ok", "Die Bank hat den Auftrag angenommen."
        text = "; ".join(dict.fromkeys(f"{c} {x}".strip() for t, c, x in self.codes if t))[:200]
        return "unklar", f"Antwort der Bank: {text}. " if text else ""

    def nach_fehler(self):
        """python-fints ist an einer Antwort gescheitert: Hat die Bank geantwortet, gilt ihre Antwort, sonst ist der Ausgang offen."""
        if self.letzte is None:
            return "unklar", ""
        self._lesen(self.letzte, {})
        return self.ergebnis()


assert hasattr(FinTS3PinTanClient, "_find_vop_format_for_segment") and hasattr(FinTS3PinTanClient, "_get_tan_segment")
