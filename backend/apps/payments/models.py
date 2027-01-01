"""
Payment collection and OTP verification (SRS §6.5, §8.2 `payment` / `otp_log`).

Two modes with different proof requirements:

* **ONLINE** — one authorisation OTP, then a UTR number and a payment screenshot.
* **COD** — two OTPs. The first authorises, the second confirms the cash was handed over.

An AI event cannot complete until ``is_verified`` is true (SRS §6.5.3).
"""

from __future__ import annotations

import hashlib

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedModel


class Payment(TimeStampedModel):
    """One payment, one AI event."""

    class Mode(models.TextChoices):
        ONLINE = "ONLINE", "Online"
        COD = "COD", "Cash on delivery"
        # A member hands over nothing. The dairy takes the charge out of her milk payment at
        # the next payout, so the row exists to be reconciled against that payout rather than
        # to record a collection — and it needs no authorisation, because nobody is being
        # asked for money. The two check constraints below only bite on ONLINE and COD, so
        # this mode can be verified on its own.
        DEDUCTION = "DEDUCT", "Deducted from milk payment"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        VERIFIED = "verified", "Verified"
        FAILED = "failed", "Failed"

    ai_event = models.OneToOneField(
        "ai_events.AIEvent", on_delete=models.PROTECT, related_name="payment"
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    mode = models.CharField(max_length=6, choices=Mode.choices)

    # Step 1 — member authorisation OTP, required for both modes.
    member_otp_verified = models.BooleanField(default=False)
    member_otp_verified_at = models.DateTimeField(null=True, blank=True)

    # ONLINE only.
    utr_number = models.CharField(max_length=40, blank=True, db_index=True)
    payment_screenshot_url = models.CharField(max_length=255, blank=True)

    # COD only — the second confirmation OTP.
    cod_otp_verified = models.BooleanField(default=False)
    cod_otp_verified_at = models.DateTimeField(null=True, blank=True)

    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    failure_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "payment"
        ordering = ["-created_at"]
        constraints = [
            # A verified ONLINE payment without its proof would defeat the point of
            # collecting it.
            models.CheckConstraint(
                condition=(
                    ~models.Q(status="verified", mode="ONLINE")
                    | (~models.Q(utr_number="") & ~models.Q(payment_screenshot_url=""))
                ),
                name="online_verified_requires_utr_and_screenshot",
            ),
            models.CheckConstraint(
                condition=(
                    ~models.Q(status="verified", mode="COD")
                    | models.Q(cod_otp_verified=True, member_otp_verified=True)
                ),
                name="cod_verified_requires_both_otps",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "-created_at"], name="payment_status_time_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.mode} ₹{self.amount} [{self.status}]"

    @property
    def is_verified(self) -> bool:
        return self.status == self.Status.VERIFIED

    @property
    def requirements_met(self) -> bool:
        """Whether everything this mode needs has been collected (SRS §6.5)."""
        # A deduction asks nothing of anybody. Nothing changed hands in the yard, so there is
        # no authorisation to collect and no proof to upload — the dairy settles it against a
        # milk payment it already owes her, and this row is what it settles against.
        if self.mode == self.Mode.DEDUCTION:
            return True
        if not self.member_otp_verified:
            return False
        if self.mode == self.Mode.ONLINE:
            return bool(self.utr_number and self.payment_screenshot_url)
        return self.cod_otp_verified


class OTPLog(models.Model):
    """
    Every OTP issued and every attempt against it (SRS §6.5.2, §8.2 `otp_log`).

    The code is stored as a salted hash, never in the clear — an OTP table readable by
    anyone with database access would undermine the entire payment authorisation flow.
    """

    class Purpose(models.TextChoices):
        LOGIN = "login", "Mait login"
        # Sent to the farmer before the capture proceeds, to establish that the person the
        # Mait says they are standing with is reachable on the number the record carries.
        # It is not a payment: nothing is charged and nothing moves. It is the answer to
        # "is this her", asked of her phone rather than of the Mait.
        FARMER_VERIFY = "farmer_verify", "Farmer identity verification"
        PAYMENT_ONLINE = "payment_online", "Online payment authorisation"
        PAYMENT_COD = "payment_cod", "COD confirmation"
        # An Admin resetting their own portal password, when the one thing they have is the
        # mobile number on their account. Maits never reach this — they have no password to
        # reset — so it is only ever the office's own door back in (SRS §6.8.1).
        PASSWORD_RESET = "password_reset", "Admin password reset"

    purpose = models.CharField(max_length=20, choices=Purpose.choices, db_index=True)
    mobile_no = models.CharField(max_length=15, db_index=True)
    otp_code_hash = models.CharField(max_length=64)
    payment = models.ForeignKey(
        Payment, null=True, blank=True, on_delete=models.CASCADE, related_name="otp_logs"
    )
    is_verified = models.BooleanField(default=False)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    sent_via = models.CharField(max_length=20, blank=True)
    gateway_message_id = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "otp_log"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["mobile_no", "purpose", "-created_at"], name="otp_mobile_purpose_idx"
            ),
            models.Index(fields=["expires_at", "is_verified"], name="otp_expiry_idx"),
        ]

    def __str__(self) -> str:
        state = "verified" if self.is_verified else "pending"
        return f"{self.purpose} → {self.mobile_no} ({state})"

    @staticmethod
    def hash_code(code: str, mobile_no: str) -> str:
        """Salt with the mobile number so identical codes to different numbers differ."""
        return hashlib.sha256(f"{code}:{mobile_no}:{settings.SECRET_KEY}".encode()).hexdigest()

    @property
    def is_expired(self) -> bool:
        return timezone.now() > self.expires_at

    @property
    def attempts_exhausted(self) -> bool:
        return self.attempt_count >= settings.OTP_MAX_ATTEMPTS

    def matches(self, code: str) -> bool:
        return self.otp_code_hash == self.hash_code(code, self.mobile_no)


class MaitPayoutScheme(TimeStampedModel):
    """
    What the dairy pays a Mait for a month's work, and what it takes back out of it.

    Not the same direction of money as everything else in this app. `Payment` is a farmer
    paying for one insemination; this is the dairy settling with the technician who performed
    them all — a commission on each, a monthly retainer once the round is big enough to be
    somebody's job, less the cost of the straws and consumables issued to them over the month.

    **One row, like `PregnancyRate`.** A `TextChoices` key rather than a singleton boolean, so
    a second payable service is a row instead of a schema change.

    **Kept out of the build on purpose.** The commission and the retainer are the terms of a
    field agent's engagement; they change by negotiation, not by deploy, and a constant here
    would mean the office asking an engineer to change somebody's pay.

    The consumable side of the recovery is *not* held here — it is `Consumable.rate`, already
    maintained on the Products screen. Two places naming the price of a glove is one place
    where the report and the indent disagree about what a glove costs. Only the straw rate
    lives here, because a straw is a `SemenBatch` and carries no price of its own.
    """

    class Scheme(models.TextChoices):
        AI = "ai", "Artificial insemination"

    scheme = models.CharField(max_length=20, choices=Scheme.choices, default=Scheme.AI, unique=True)
    commission_per_ai = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="Paid to the Mait for one completed insemination, in rupees.",
    )
    sex_sorted_commission_per_ai = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=725,
        help_text=(
            "Paid to the Mait for one completed insemination done with a sex-sorted (sexed) "
            "straw, in rupees — in place of `commission_per_ai`, not on top of it."
        ),
    )
    monthly_fixed_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text=(
            "A flat monthly amount on top of the commission, paid only to a Mait who "
            "reached `fixed_min_ai` inseminations in the month. Zero switches it off."
        ),
    )
    fixed_min_ai = models.PositiveSmallIntegerField(
        default=0,
        help_text=(
            "Inseminations needed in the month to earn `monthly_fixed_amount`. The test is "
            "'at least this many' — a Mait on exactly the threshold earns it."
        ),
    )
    straw_rate = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text=(
            "Recovered from the payout for each semen straw issued to the Mait during the "
            "month, in rupees. Consumables are recovered at `Consumable.rate` instead — the "
            "Products screen owns those."
        ),
    )

    class Meta:
        db_table = "mait_payout_scheme"

    def __str__(self) -> str:
        return (
            f"{self.get_scheme_display()}: ₹{self.commission_per_ai}/AI, "
            f"₹{self.monthly_fixed_amount} above {self.fixed_min_ai}"
        )

    @classmethod
    def current(cls) -> MaitPayoutScheme:
        """
        The scheme in force, created empty if the row has somehow gone.

        Every figure defaults to zero rather than to the terms that happened to be current
        when this was written. A payout report is read as a bank instruction, and a number
        invented by a fallback is the worst possible thing for it to carry — a zero is
        visibly wrong and gets fixed, a plausible 220 gets paid.
        """
        scheme, _ = cls.objects.get_or_create(scheme=cls.Scheme.AI)
        return scheme


class MaitPaymentRun(TimeStampedModel):
    """
    One month's MAIT payment as it was actually made: the Payment Summary.

    Created when the office uploads Finance's payment sheet for the month. At that moment the
    month's payout (``payout.build_payout``) and the AI still unsettled with members are
    **frozen** into one ``MaitPaymentLine`` per MAIT, because this record answers "what was
    paid, against what" and must not move when a member's milk later settles an AI or a rate
    is corrected. What *does* move is reported beside it, not inside it: how many of the frozen
    unsettled AI members have settled since (a credit owed back to the MAIT).

    A re-upload of Finance's sheet updates the paid amounts only; the frozen figures stay.
    """

    #: The first day of the month paid.
    month = models.DateField(unique=True)
    #: Finance's own count of the AI it paid for, as the office was told it. Optional.
    finance_ai_count = models.PositiveIntegerField(null=True, blank=True)
    source_filename = models.CharField(max_length=255, blank=True, default="")
    #: Finance rows whose vendor code matched no MAIT: ``[{"vendor_code", "paid"}]``.
    unmatched = models.JSONField(default=list, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        db_table = "mait_payment_run"
        ordering = ["-month"]

    def __str__(self) -> str:
        return f"MAIT payment {self.month:%B %Y}"


class MaitPaymentLine(models.Model):
    """One MAIT's row of a ``MaitPaymentRun``, frozen when Finance's payment was recorded."""

    run = models.ForeignKey(MaitPaymentRun, on_delete=models.CASCADE, related_name="lines")
    mait = models.ForeignKey(
        "masterdata.Mait", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # Who they were on the day — a snapshot, so a renamed MAIT or a moved MPP does not rewrite
    # a month that has been paid.
    mcc_name = models.CharField(max_length=120, blank=True, default="")
    mait_name = models.CharField(max_length=150, blank=True, default="")
    vendor_code = models.CharField(max_length=20, blank=True, default="", db_index=True)

    ai_performed = models.PositiveIntegerField(default=0)
    conventional_ai = models.PositiveIntegerField(default=0)
    sexed_ai = models.PositiveIntegerField(default=0)
    #: The MAIT's AI in the month whose member charge was still unrecovered when paid.
    unsettled_ai = models.PositiveIntegerField(default=0)
    #: Those events' ids and the commission held back for each: ``[{"id", "recovery"}]``.
    unsettled_events = models.JSONField(default=list, blank=True)

    gross_incentive = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    material_deduction = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    unsettled_recovery = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    net_payable = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    #: What Finance paid. ``None`` when Finance's sheet has no row for this MAIT.
    finance_paid = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    class Meta:
        db_table = "mait_payment_line"
        ordering = ["mcc_name", "mait_name"]

    def __str__(self) -> str:
        return f"{self.mait_name} ({self.vendor_code}) {self.run.month:%b %Y}"

    @property
    def has_payment_record(self) -> bool:
        return self.finance_paid is not None


class MaitAISettlement(TimeStampedModel):
    """One member's unsettled AI cleared by docking the MAIT's payment — a row of Finance's
    "settled from MAIT payment" sheet.

    The office downloads the Unsettled AI list, Finance marks the balances it recovered from the
    MAITs (the MAIT then takes the cash from the member directly), and uploads the sheet back
    here. Each row records the rupees settled for one member.

    **It does not touch the milk carry-forward ledger.** The SUGAM demand and the MAIT Payment
    Summary still read the raw milk balance — the summary must, or it would credit a held-back
    commission back to the very MAIT that covered the charge. What this nets down is only what the
    Unsettled AI card and its export show (``office_unsettled_ledgers``): a member whose balance is
    now covered drops off, and one who has taken fresh AI beyond it shows only the new shortfall.

    **Grouped by ``source_filename``.** Re-uploading the same sheet replaces that sheet's rows
    rather than doubling the credit; a different sheet adds to it, so successive periods accumulate.
    """

    member = models.ForeignKey(
        "masterdata.Member", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # Snapshots, so the settled list downloads whole even when a code matched no member, or a
    # member later moves MPP and her codes change.
    member_code = models.CharField(max_length=20, db_index=True)
    member_name = models.CharField(max_length=150, blank=True, default="")
    sap_vendor = models.CharField(max_length=20, blank=True, default="")
    mpp_code = models.CharField(max_length=15, blank=True, default="")
    mpp_name = models.CharField(max_length=120, blank=True, default="")
    mait_name = models.CharField(max_length=150, blank=True, default="")
    #: Rupees settled for the member — the outstanding balance Finance recovered from the MAIT.
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    source_filename = models.CharField(max_length=255, blank=True, default="", db_index=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        db_table = "mait_ai_settlement"
        ordering = ["-created_at", "member_code"]

    def __str__(self) -> str:
        return f"{self.member_code} ₹{self.amount} (settled from MAIT payment)"

    @property
    def matched(self) -> bool:
        """Whether this row's member code resolved to a member — an unmatched row credits nobody."""
        return self.member_id is not None


class MaitPayoutAdjustment(TimeStampedModel):
    """
    A manual correction to what a MAIT is recovered for one material in one month, applied on
    the derived payout without touching the inventory ledger.

    The payout recovers every straw and consumable a MAIT was issued or hand-credited in the
    month. When the office credits stock by hand and gets the count wrong — a duplicate entry,
    a figure typed twice — the straws are usually already consumed by real, paid inseminations
    by the time anyone notices, so the ledger cannot be unwound to fix it: deleting the credit
    would orphan those events and drive the never-negative balance below zero. This row is the
    correction the payout can apply anyway. It adjusts the recovered *quantity* of one material,
    for one MAIT, in one month, and leaves the inventory ledger and every AI event exactly as
    they are.

    ``quantity_delta`` is added to the hand-credited ("added by admin") quantity of
    ``material_key`` before it is recovered — a negative value recovers fewer, floored at zero.
    The rupee effect follows from the material's catalogue rate, so there is still one price.
    """

    mait = models.ForeignKey(
        "masterdata.Mait", on_delete=models.CASCADE, related_name="payout_adjustments"
    )
    #: First day of the month the adjustment applies to.
    month = models.DateField()
    #: Which material column, keyed as in ``payout.MATERIAL_KEYS`` (e.g. "semen", "gloves").
    material_key = models.CharField(max_length=30)
    #: Added to the hand-credited quantity before recovery. Negative recovers fewer.
    quantity_delta = models.IntegerField()
    reason = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        db_table = "mait_payout_adjustment"
        ordering = ["-month", "mait_id"]
        constraints = [
            # One correction per MAIT, month and material — a second is an edit of the first,
            # not a stack of deltas that nobody can read the net of.
            models.UniqueConstraint(
                fields=["mait", "month", "material_key"], name="uniq_payout_adjustment"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.mait_id} {self.month:%b %Y} {self.material_key} {self.quantity_delta:+d}"
