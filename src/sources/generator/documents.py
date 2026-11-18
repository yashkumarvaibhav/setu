"""The Part C unstructured corpus: free-text documents about the same world (`Part C`).

The structured stores say *what* happened as rows. These documents say it the way the
authorities actually write it down: an FIR narrative, a surveyor's report, a case dossier,
a notice, a transfer letter, a news bulletin. Three properties make them a fair test of
"search the unstructured data that is highly correlated to the query context".

**They carry no keys.** A document names a vehicle by its plate in whatever spelling the
writer used (spaced, hyphenated, compact, lower-case), names people and organisations in
prose, and cites identifiers (an FIR number, a policy, a claim) in running text. Nothing
links a document to a row except what a reader — or a retriever — can recognise in the text.

**They are about the same entities as the rows, not only the queried one.** An owner's other
vehicle, a surveyor's other claims, an officer's other cases and a police station's other
reports appear in documents the queried plate never touches. That is what makes
*context*-driven retrieval different from keyword search on the plate: the entities a
database neighbourhood surfaces are the bridge to documents the plate alone cannot find.

**They include look-alikes.** Several documents describe other vehicles, other owners in the
same city, and the same insurer's other claims, so retrieval that matches on a city or a
company name alone returns plausible, wrong documents.

Everything is synthetic and seeded independently of the Part A stream; a plate always comes
from the reserved ``ZZ`` block and no real person, policy or case appears.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from random import Random
from typing import TYPE_CHECKING, Any

from .catalog import ASOF, SEED
from .plates import Plate

if TYPE_CHECKING:
    from .build import Corpus

JsonDict = dict[str, Any]

DOCUMENT_SEED = SEED * 17 + 3
"""Independent of both the Part A stream and the Part C table stream."""

NEWS_ITEMS = 36
GRIEVANCES = 20
SPEED_NOTICE_DOCUMENTS = 70
TRANSFER_LETTERS = 40
LIEN_LETTERS = 30

STYLES = ("spaced", "hyphenated", "compact", "lower")

# Domain vocabulary shared with the query side (`mediator.intent`): the words an operator
# types ("stolen", "uninsured") and the words the documents use ("theft", "lapsed").
OPENERS_FIR = (
    "The complainant appeared before the duty officer and stated",
    "On the written complaint of the registered owner it is recorded",
    "The undersigned records the following complaint",
)
CLOSERS_FIR = (
    "The matter has been entered in the register and a lookout request was sent to the "
    "highway camera operators.",
    "Copies were forwarded to the Department of Transport and to the insurer on record.",
    "The complainant was advised to preserve the original registration papers.",
)


def _spell(plate: Plate, style: str) -> str:
    return {
        "spaced": plate.spaced,
        "hyphenated": plate.hyphenated,
        "compact": plate.compact,
        "lower": plate.lower,
    }[style]


def _date(value: date) -> str:
    return value.strftime("%d %B %Y")


class _Writer:
    """Accumulates documents with stable ids and a per-document plate spelling."""

    def __init__(self, rng: Random) -> None:
        self.rng = rng
        self.documents: list[JsonDict] = []

    def add(
        self,
        kind: str,
        title: str,
        issued_by: str,
        published_on: date,
        body: str,
    ) -> None:
        number = len(self.documents) + 1
        self.documents.append(
            {
                "doc_id": f"DOC-ZZ-{number:06d}",
                "doc_type": kind,
                "title": title,
                "issued_by": issued_by,
                "published_on": published_on.isoformat(),
                "body": " ".join(body.split()),
            }
        )

    def style(self) -> str:
        return self.rng.choice(STYLES)


def build_documents(corpus: Corpus) -> list[JsonDict]:
    """Pure function of the finished corpus. No I/O, no draw from any other stream."""
    rng = Random(DOCUMENT_SEED)
    writer = _Writer(rng)
    world = _World(corpus)
    _firs(writer, world)
    _recoveries(writer, world)
    _scrappage(writer, world)
    _claim_reports(writer, world)
    _case_dossiers(writer, world)
    _challan_notices(writer, world)
    _speed_notices(writer, world)
    _transfer_letters(writer, world)
    _lien_letters(writer, world)
    _grievances(writer, world)
    _news(writer, world)
    return writer.documents


class _World:
    """Lookups over the finished corpus, built once."""

    def __init__(self, corpus: Corpus) -> None:
        self.corpus = corpus
        self.vehicle = {v.canon: v for v in corpus.vehicles}
        self.registration = {str(r["registration_mark"]): r for r in corpus.registrations}
        self.owner = {int(str(o["owner_id"])): o for o in corpus.owners}
        self.insurer = {str(i["insurer_code"]): str(i["insurer_name"]) for i in corpus.insurers}
        self.policies: dict[str, list[JsonDict]] = {}
        for policy in corpus.policies:
            self.policies.setdefault(str(policy["vehicle_regn"]), []).append(policy)
        self.policy = {str(p["policy_no"]): p for p in corpus.policies}
        self.claim_by_id = {str(c["claim_id"]): c for c in corpus.claims}
        self.camera = {str(c["camera_id"]): c for c in corpus.cameras}
        self.read = {int(str(r["read_id"])): r for r in corpus.plate_reads}
        self.hypothecation = {
            str(h["registration_mark"]): h for h in corpus.hypothecation
        }
        self.surveyor = {str(s["surveyor_id"]): s for s in corpus.context.surveyor}
        self.officer = {str(o["officer_id"]): o for o in corpus.context.officer}
        self.violation = {str(v["violation_id"]): v for v in corpus.context.speed_violation}
        self.actions: dict[str, list[JsonDict]] = {}
        for action in corpus.context.case_action:
            self.actions.setdefault(str(action["case_ref"]), []).append(action)
        self.payments: dict[str, list[JsonDict]] = {}
        for payment in corpus.context.challan_payment:
            self.payments.setdefault(str(payment["challan_no"]), []).append(payment)
        self.investigation = {
            r["fir_no"]: r for r in corpus.context.theft_investigation
        }
        self.recovery = {r["fir_no"]: r for r in corpus.context.recovery_event}
        self.inspection = {r["cert_no"]: r for r in corpus.context.scrap_inspection}

    def plate(self, canon: str) -> Plate:
        return Plate(canon.upper())

    def owner_of(self, canon: str) -> tuple[str, str, str]:
        vehicle = self.vehicle[canon.upper()]
        return vehicle.full_name, vehicle.city, vehicle.address_line

    def insurer_and_policy(self, canon: str) -> tuple[str, str] | None:
        found = self.policies.get(canon.upper())
        if not found:
            return None
        policy = found[-1]
        return self.insurer[str(policy["insurer_code"])], str(policy["policy_no"])

    def mark(self, canon: str) -> str:
        return self.plate(canon).hyphenated


def _firs(writer: _Writer, world: _World) -> None:
    rng = writer.rng
    for report in world.corpus.theft_reports:
        canon = report["veh_reg_num"].upper()
        vehicle = world.vehicle[canon]
        plate = world.plate(canon)
        spelled = _spell(plate, writer.style())
        reported = datetime.strptime(report["reported_on"], "%Y/%m/%d").date()
        insured = world.insurer_and_policy(canon)
        investigation = world.investigation[report["fir_no"]]
        camera = world.camera[rng.choice(sorted(world.camera))]
        insurance_line = (
            f"The vehicle is insured with {insured[0]} under policy {insured[1]}. "
            if insured
            else "The complainant could not produce a current insurance policy. "
        )
        body = f"""
        First Information Report {report['fir_no']}, registered at {report['police_station']},
        {report['district']}, on {_date(reported)}. {rng.choice(OPENERS_FIR)} that the
        {vehicle.colour.lower()} {vehicle.make} {vehicle.model} bearing registration {spelled}
        (chassis CH{canon}, engine EN{canon}) was stolen from outside the residence of
        {vehicle.full_name}, {vehicle.address_line}, {vehicle.city}. The vehicle was last seen
        near {camera['location_name']} on {camera['highway_code']}. {insurance_line}
        The case was assigned to {investigation['investigating_officer']} and is recorded as
        {report['recovery_status'].replace('_', ' ').lower()}. {rng.choice(CLOSERS_FIR)}
        """
        writer.add(
            "fir",
            f"FIR {report['fir_no']} — vehicle theft at {report['district']}",
            report["police_station"],
            reported,
            body,
        )


def _recoveries(writer: _Writer, world: _World) -> None:
    for report in world.corpus.theft_reports:
        recovery = world.recovery.get(report["fir_no"])
        if recovery is None:
            continue
        canon = report["veh_reg_num"].upper()
        vehicle = world.vehicle[canon]
        spelled = _spell(world.plate(canon), writer.style())
        recovered = datetime.strptime(recovery["recovered_on"], "%Y/%m/%d").date()
        body = f"""
        Recovery memorandum for {report['fir_no']}. On {_date(recovered)} the {vehicle.make}
        {vehicle.model} registered as {spelled} was located at {recovery['recovery_location']}
        and recovered by the {report['police_station']} patrol. The vehicle is
        {recovery['vehicle_condition'].lower()}. It was released to {vehicle.full_name} of
        {vehicle.city} against a written undertaking, and the lookout request was withdrawn.
        The owner remains the registered owner; no insurance claim is pending on this recovery.
        """
        writer.add(
            "recovery_memo",
            f"Recovery of stolen vehicle — {report['fir_no']}",
            report["police_station"],
            recovered,
            body,
        )


def _scrappage(writer: _Writer, world: _World) -> None:
    for scrap in world.corpus.scrappage:
        canon = scrap["veh_reg_num"].upper()
        vehicle = world.vehicle[canon]
        spelled = _spell(world.plate(canon), writer.style())
        inspection = world.inspection[scrap["cert_no"]]
        scrapped = datetime.strptime(scrap["scrapped_on"], "%Y/%m/%d").date()
        body = f"""
        Certificate of vehicle scrappage {scrap['cert_no']} issued by {scrap['facility_name']}
        (facility {scrap['facility_code']}) on {_date(scrapped)}. The vehicle {spelled},
        a {vehicle.colour.lower()} {vehicle.make} {vehicle.model} with chassis CH{canon},
        previously registered to {vehicle.full_name} of {vehicle.city}, was crushed after
        inspection by {inspection['inspector_name']} on {inspection['inspected_on']}.
        Inspection outcome: {inspection['outcome'].replace('_', ' ').lower()}.
        Recorded hulk weight {scrap['hulk_weight_kg']} kg. The registering authority is
        requested to cancel the registration; the vehicle must not appear on the road again.
        """
        writer.add(
            "scrappage_certificate",
            f"Scrappage certificate {scrap['cert_no']}",
            scrap["facility_name"],
            scrapped,
            body,
        )


def _claim_reports(writer: _Writer, world: _World) -> None:
    for assessment in world.corpus.context.claim_assessment:
        claim = world.claim_by_id[str(assessment["claim_id"])]
        policy = world.policy[str(claim["policy_no"])]
        canon = str(policy["vehicle_regn"])
        vehicle = world.vehicle[canon]
        surveyor = world.surveyor[str(assessment["surveyor_id"])]
        insurer = world.insurer[str(policy["insurer_code"])]
        spelled = _spell(world.plate(canon), writer.style())
        filed = datetime.strptime(str(claim["claim_dt"]), "%d-%m-%Y").date()
        body = f"""
        Surveyor's report on claim {claim['claim_id']} under policy {policy['policy_no']}
        issued by {insurer}. The insured vehicle {spelled} ({vehicle.make} {vehicle.model},
        owner {vehicle.full_name}, {vehicle.city}) was inspected by {surveyor['surveyor_name']}
        of {surveyor['city']} on {assessment['assessed_on']}. The claim of
        INR {claim['claim_amount_inr']} was assessed at INR {assessment['assessed_amount_inr']}.
        Finding: {assessment['finding']} Current claim status: {str(claim['claim_status']).lower()}.
        This report is confidential to the insurer and the claimant.
        """
        writer.add(
            "surveyor_report",
            f"Surveyor report — claim {claim['claim_id']}",
            insurer,
            filed + timedelta(days=9),
            body,
        )


def _case_dossiers(writer: _Writer, world: _World) -> None:
    for case in world.corpus.enforcement_cases:
        canon = str(case["vehicle_id"])
        vehicle = world.vehicle[canon]
        spelled = _spell(world.plate(canon), writer.style())
        opened = datetime.strptime(str(case["opened_on"]), "%d/%m/%Y").date()
        steps = []
        for action in world.actions.get(str(case["case_ref"]), []):
            officer = world.officer[str(action["officer_id"])]
            steps.append(
                f"{action['taken_on']}: {action['action'].replace('_', ' ').lower()} by "
                f"{officer['rank']} {officer['officer_name']} ({officer['zone']})"
            )
        category = str(case["category"]).replace("_", " ").lower()
        reporter: dict[str, str] = dict(case["reported_by"])  # type: ignore[call-overload]
        body = f"""
        Enforcement dossier {case['case_ref']}, opened on {_date(opened)} against vehicle
        {spelled}, a {vehicle.make} {vehicle.model} registered to {vehicle.full_name} of
        {vehicle.city}. Category: {category}. Severity {str(case['severity']).lower()}, status
        {str(case['status']).replace('_', ' ').lower()}. Reported by {reporter['first_name']}
        {reporter['last_name']}. Action log: {'; '.join(steps) if steps else 'none recorded'}.
        The evidence bundle was assembled from highway camera reads and the registration extract.
        """
        writer.add(
            "case_dossier",
            f"Enforcement dossier {case['case_ref']} — {category}",
            "Ministry of Road Transport & Highways",
            opened,
            body,
        )


def _challan_notices(writer: _Writer, world: _World) -> None:
    for challan in world.corpus.challans:
        canon = str(challan["vehicle_id"])
        vehicle = world.vehicle[canon]
        spelled = _spell(world.plate(canon), writer.style())
        issued = datetime.strptime(str(challan["issued_on"]), "%d/%m/%Y").date()
        attempts = world.payments.get(str(challan["challan_no"]), [])
        payment = (
            f"{len(attempts)} payment attempt(s) failed, the last by "
            f"{attempts[-1]['payment_mode']} on {attempts[-1]['attempted_on']}, receipt "
            f"{attempts[-1]['receipt_no']}."
            if attempts
            else "No payment has been received."
        )
        body = f"""
        Notice of challan {challan['challan_no']} issued on {_date(issued)} to
        {vehicle.full_name}, {vehicle.address_line}, {vehicle.city}, for vehicle {spelled}
        under section {challan['section']} of the Motor Vehicles framework: driving without
        valid insurance cover. Penalty INR {challan['amount_inr']}. {payment}
        Unpaid challans are referred to the enforcement register.
        """
        writer.add(
            "challan_notice",
            f"Challan notice {challan['challan_no']}",
            "Ministry of Road Transport & Highways",
            issued,
            body,
        )


def _speed_notices(writer: _Writer, world: _World) -> None:
    rng = writer.rng
    fixtures = {str(r["read_id"]) for r in world.corpus.plate_reads
                if str(r["plate_text"]).replace(" ", "") in {
                    "ZZ0AAA0001", "ZZ0AAA0005", "ZZ0AAA0006", "ZZ0AAA0009", "ZZ0AAA0012"}}
    chosen: list[JsonDict] = []
    spare: list[JsonDict] = []
    for notice in world.corpus.context.violation_notice:
        violation = world.violation[str(notice["violation_id"])]
        (chosen if str(violation["read_id"]) in fixtures else spare).append(notice)
    chosen.extend(rng.sample(spare, max(0, SPEED_NOTICE_DOCUMENTS - len(chosen))))
    for notice in sorted(chosen, key=lambda n: str(n["notice_id"])):
        violation = world.violation[str(notice["violation_id"])]
        read = world.read[int(str(violation["read_id"]))]
        camera = world.camera[str(read["camera_id"])]
        canon = str(read["plate_text"]).replace(" ", "")
        vehicle = world.vehicle.get(canon)
        owner = f"{vehicle.full_name} of {vehicle.city}" if vehicle else "the registered owner"
        spelled = _spell(world.plate(canon), writer.style()) if vehicle else str(
            read["plate_text"]
        )
        issued = date.fromisoformat(str(notice["issued_on"]))
        body = f"""
        Traffic violation notice {notice['notice_id']} for violation {violation['violation_id']}.
        The camera at {camera['location_name']} ({camera['highway_code']}, jurisdiction
        {camera['jurisdiction']}) recorded vehicle {spelled} at {violation['recorded_kmph']} km/h
        in a {violation['limit_kmph']} km/h zone on {read['captured_at']}. The violation is
        classed {str(violation['severity']).lower()} ({str(violation['violation_type']).replace(
        '_', ' ').lower()}). The notice to {owner} was {str(notice['delivery_status']).replace(
        '_', ' ').lower()}. {notice['remarks']}
        """
        writer.add(
            "violation_notice",
            f"Traffic violation notice {notice['notice_id']}",
            "State Traffic Police",
            issued,
            body,
        )


def _transfer_letters(writer: _Writer, world: _World) -> None:
    rng = writer.rng
    transfers = sorted(world.corpus.context.ownership_transfer, key=lambda t: str(t["transfer_id"]))
    fixtures = [t for t in transfers if str(t["registration_mark"]).replace("-", "") in {
        "ZZ0AAA0001", "ZZ0AAA0005", "ZZ0AAA0006", "ZZ0AAA0009", "ZZ0AAA0012"}]
    rest = [t for t in transfers if t not in fixtures]
    picked = fixtures + rng.sample(rest, max(0, TRANSFER_LETTERS - len(fixtures)))
    for transfer in sorted(picked, key=lambda t: str(t["transfer_id"])):
        canon = str(transfer["registration_mark"]).replace("-", "")
        vehicle = world.vehicle[canon]
        previous = world.owner[int(transfer["from_owner_id"])]
        current = world.owner[int(transfer["to_owner_id"])]
        spelled = _spell(world.plate(canon), writer.style())
        when = date.fromisoformat(str(transfer["transferred_on"]))
        lien = world.hypothecation.get(str(transfer["registration_mark"]))
        lien_line = (
            f"The vehicle is hypothecated to {lien['financier_name']}; the lien "
            f"{'remains active' if lien['hp_active'] else 'has been discharged'}."
            if lien
            else "No hypothecation is recorded against the vehicle."
        )
        body = f"""
        Transfer of ownership {transfer['transfer_id']}. On {_date(when)} the registration of
        {spelled}, a {vehicle.make} {vehicle.model}, passed from {previous['owner_full_name']}
        of {previous['city']} to {current['owner_full_name']} of {current['city']} by
        {str(transfer['reason']).lower()}. {lien_line} The previous owner is relieved of
        liability from the date of transfer, and the new owner must renew the insurance cover.
        """
        writer.add(
            "transfer_letter",
            f"Transfer of ownership {transfer['transfer_id']}",
            "Department of Transport",
            when,
            body,
        )


def _lien_letters(writer: _Writer, world: _World) -> None:
    rng = writer.rng
    active = sorted(
        (h for h in world.corpus.hypothecation if h["hp_active"]),
        key=lambda h: str(h["registration_mark"]),
    )
    must = [h for h in active if str(h["registration_mark"]).replace("-", "") == "ZZ0AAA0005"]
    rest = [h for h in active if h not in must]
    picked = must + rng.sample(rest, min(len(rest), LIEN_LETTERS - len(must)))
    for lien in sorted(picked, key=lambda h: str(h["registration_mark"])):
        canon = str(lien["registration_mark"]).replace("-", "")
        vehicle = world.vehicle[canon]
        spelled = _spell(world.plate(canon), writer.style())
        body = f"""
        {lien['financier_name']} confirms a subsisting hypothecation over vehicle {spelled},
        a {vehicle.colour.lower()} {vehicle.make} {vehicle.model}, financed for
        {vehicle.full_name} of {vehicle.city}. The vehicle may not be transferred, scrapped or
        exported without a no-objection certificate. {lien['financier_name']} must be named as
        the interested party on any insurance policy and any claim settlement.
        """
        writer.add(
            "lien_letter",
            f"Hypothecation confirmation — {lien['financier_name']}",
            str(lien["financier_name"]),
            ASOF - timedelta(days=rng.randint(30, 400)),
            body,
        )


def _grievances(writer: _Writer, world: _World) -> None:
    rng = writer.rng
    cases = sorted(world.corpus.enforcement_cases, key=lambda c: str(c["case_ref"]))
    challans = {str(c["vehicle_id"]): c for c in world.corpus.challans}
    for case in rng.sample(cases, GRIEVANCES):
        canon = str(case["vehicle_id"])
        vehicle = world.vehicle[canon]
        spelled = _spell(world.plate(canon), writer.style())
        challan = challans.get(canon)
        reference = (
            f"challan {challan['challan_no']}" if challan else f"case {case['case_ref']}"
        )
        insured = world.insurer_and_policy(canon)
        visited = _date(ASOF - timedelta(days=3))
        policy_line = (
            f"I hold policy {insured[1]} with {insured[0]} and request the {reference} be "
            f"reviewed." if insured else f"I request that {reference} be reviewed."
        )
        body = f"""
        Grievance from {vehicle.full_name}, {vehicle.address_line}, {vehicle.city}, mobile
        {vehicle.mobile}. I own vehicle {spelled} and have been served {reference}, which I
        believe to be incorrect. {policy_line} I attended the office on {visited}
        and was told the file is with the enforcement officer. Please confirm in writing.
        """
        writer.add(
            "grievance",
            f"Grievance regarding {reference}",
            vehicle.full_name,
            ASOF - timedelta(days=rng.randint(1, 30)),
            body,
        )


def _news(writer: _Writer, world: _World) -> None:
    rng = writer.rng
    cities = sorted({v.city for v in world.corpus.vehicles if v.city})
    stations = sorted({r["police_station"] for r in world.corpus.theft_reports})
    insurers = sorted(world.insurer.values())
    financiers = sorted({str(h["financier_name"]) for h in world.corpus.hypothecation})
    highways = sorted({str(c["highway_code"]) for c in world.corpus.cameras})
    places = sorted({str(c["location_name"]) for c in world.corpus.cameras})
    facilities = sorted({s["facility_name"] for s in world.corpus.scrappage})
    surveyors = sorted(world.surveyor.values(), key=lambda s: str(s["surveyor_id"]))
    officers = sorted(world.officer.values(), key=lambda o: str(o["officer_id"]))

    templates = (
        lambda: (
            "Uninsured-vehicle drive on {h}",
            "State Traffic Police",
            f"{rng.choice(stations)} will run a drive against uninsured vehicles along "
            f"{rng.choice(highways)} near {rng.choice(places)} this month. Officers will check "
            f"cover with {rng.choice(insurers)} and other insurers through the integrated "
            f"register. Owners in {rng.choice(cities)} are advised to renew lapsed policies.",
        ),
        lambda: (
            "Theft ring suspected around {c}",
            rng.choice(stations),
            f"Police at {rng.choice(stations)} are examining a cluster of vehicle thefts in "
            f"{rng.choice(cities)}. Stolen vehicles were last seen near {rng.choice(places)}. "
            f"Residents should report suspicious activity and check that hypothecation "
            f"records with {rng.choice(financiers)} are current.",
        ),
        lambda: (
            "{i} streamlines claim assessment",
            rng.choice(insurers),
            f"{rng.choice(insurers)} has expanded its surveyor panel, adding "
            f"{rng.choice(surveyors)['surveyor_name']} and "
            f"{rng.choice(surveyors)['surveyor_name']} to inspect motor claims in "
            f"{rng.choice(cities)}. Settlement times for assessed claims are expected to fall.",
        ),
        lambda: (
            "Scrap facility authorised in {c}",
            "Ministry of Road Transport & Highways",
            f"{rng.choice(facilities)} has been re-authorised to scrap end-of-life vehicles. "
            f"Certificates must be reported to the registering authority so registrations are "
            f"cancelled; scrapped vehicles seen on the road will be treated as a serious "
            f"offence along {rng.choice(highways)}.",
        ),
        lambda: (
            "Enforcement zone changes announced",
            "Ministry of Road Transport & Highways",
            f"{rng.choice(officers)['rank']} {rng.choice(officers)['officer_name']} announced "
            f"revised enforcement zones. Cases arising on {rng.choice(highways)} will be "
            f"handled from the {rng.choice(officers)['zone']} office, and unpaid challans "
            f"will be escalated after thirty days.",
        ),
        lambda: (
            "Speed limits tightened near {p}",
            "State Traffic Police",
            f"The limit near {rng.choice(places)} on {rng.choice(highways)} has been reduced "
            f"after repeated violations. Camera notices will be posted to registered owners "
            f"and returned notices will be re-served through {rng.choice(stations)}.",
        ),
    )
    for number in range(NEWS_ITEMS):
        title, issued_by, text = templates[number % len(templates)]()
        title = (
            title.replace("{h}", rng.choice(highways))
            .replace("{c}", rng.choice(cities))
            .replace("{p}", rng.choice(places))
            .replace("{i}", rng.choice(insurers))
        )
        writer.add(
            "bulletin",
            title,
            issued_by,
            ASOF - timedelta(days=rng.randint(1, 90)),
            text,
        )
