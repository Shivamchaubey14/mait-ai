/**
 * AI event detail (W6).
 *
 * This is the screen a dispute is settled on: a farmer says no insemination happened, or a
 * Mait says the payment was taken. So it shows the evidence — the straw that was deducted,
 * the photo with its stamp, the GPS pin, and the trail of who moved the event when.
 *
 * Nothing here is editable. An admin correcting a field event after the fact would destroy
 * the only thing this record is for.
 */

(function (MaitAI, $) {
  'use strict';

  const ui = MaitAI.ui;

  const STATUS_TONE = {
    completed: 'good',
    payment_pending: 'warn',
    photo_captured: 'info',
    straw_verified: 'info',
    draft: null,
    cancelled: 'bad',
  };

  /* Which glyph a tone gets on the Status tile. Waiting is a clock, not a warning triangle —
     an event at step 5 has not gone wrong, it has not finished. */
  const TONE_ICON = { good: 'good', warn: 'clock', bad: 'bad', info: 'info' };

  /* Pregnancy outcomes are not symmetrical and neither are their colours: pregnant is the
     result the platform exists to produce, not-pregnant is the one that cost somebody
     money, and unsure is neither — it is a visit that has to happen again. */
  const OUTCOME_TONE = { pregnant: 'good', not_pregnant: 'bad', unsure: 'warn' };

  /** Put a tile's tone on, having cleared whichever one was there before. */
  function tone($tile, name) {
    $tile.removeClass('tile--good tile--warn tile--bad tile--info');
    if (name) {
      $tile.addClass('tile--' + name);
    }
  }

  function eventId() {
    const match = /[?&]id=(\d+)/.exec(window.location.search);
    return match ? match[1] : null;
  }

  /* The office-side completion is the same back-office correction a delete is, so the same
     admins get it — super_admin / admin, never a Normal User — and the API gates it to exactly
     that set. Read once at boot from the profile cached at sign-in; this only decides whether to
     draw the button, the server decides whether to honour it. Mirrors ai-events.js. */
  let canComplete = false;

  function readCanComplete() {
    const profile = MaitAI.api.profile.get();
    const role = profile && profile.role;
    return role === 'super_admin' || role === 'admin';
  }

  /* An event the office may close: a member's capture the Mait left at photo_captured or
     payment_pending whose deduction is already recorded and verified. A non-member is left out —
     she authorises her own payment with a code the office cannot enter — as is any event whose
     payment has not landed, which is finance's to record. The server enforces all of this; the
     same test here just keeps the panel off a record it could never complete. */
  function completable(event) {
    return (
      canComplete &&
      event.owner_type === 'member' &&
      (event.status === 'photo_captured' || event.status === 'payment_pending') &&
      !!event.payment &&
      event.payment.is_verified === true
    );
  }

  /* A member capture the office can finish only by waiving the proof photo: stuck at
     straw_verified (no photo ever arrived), or short of a verified payment — the cases the
     ordinary complete above refuses. The server still enforces every precondition; this only
     decides whether to draw the graver button. */
  function forceable(event) {
    return (
      canComplete &&
      event.owner_type === 'member' &&
      (event.status === 'straw_verified' ||
        event.status === 'photo_captured' ||
        event.status === 'payment_pending') &&
      !completable(event)
    );
  }

  /* An unfinished capture with no proof photo on file, which the office may supply the photo
     for — the Mait sent it another way because the handset never got it to the server. Member
     or non-member alike: a photo moves no money and no stock. The server enforces the same
     test (and never replaces a photo already on file); this only decides whether to draw it. */
  function uploadable(event) {
    return (
      canComplete &&
      !event.ai_photo_url &&
      (event.status === 'straw_verified' ||
        event.status === 'photo_captured' ||
        event.status === 'payment_pending')
    );
  }

  /* The photo the upload needs, checked before anything is sent so a wrong file is told apart
     at once rather than after an 8 MB round trip. The server checks both again. */
  const MAX_PHOTO_BYTES = 8 * 1024 * 1024;

  /* The event the panel was last drawn for: the force button's label and its confirm depend on
     whether a photo is on file, and the click handler is bound once at boot. */
  let current = null;

  /* Draw the office panel: any of Upload proof photo, Complete this event and the force close,
     or nothing. A capture with its photo and verified payment gets the ordinary "Complete this
     event"; one with no photo gets "Upload proof photo" first — supplying the evidence is the
     press to prefer — and, for a member, "Complete without photo" beneath it, with a note that
     says what each one does. Once a photo is on file the force close no longer waives anything,
     so it reads as a plain solid "Complete this event". Hidden everywhere else, including the
     moment after a completion lands — the vanished panel is itself the confirmation. */
  function renderAction(event) {
    current = event;
    const normal = completable(event);
    const force = !normal && forceable(event);
    const upload = uploadable(event);
    const hasPhoto = !!event.ai_photo_url;

    $('#office-action').prop('hidden', !(normal || force || upload));
    $('#office-upload').prop('hidden', !upload);
    $('#office-upload-hint').prop('hidden', !upload);
    $('#office-complete').prop('hidden', !normal);
    $('#office-force')
      .prop('hidden', !force)
      .toggleClass('btn--warn', hasPhoto)
      .toggleClass('btn--warn-outline', !hasPhoto)
      .text(forceLabel(event));

    if (!(normal || force || upload)) {
      return;
    }

    let note;
    if (normal) {
      note =
        'This member capture reached payment but never got its final close. Completing it ' +
        "here deducts the straw from the Mait's stock, records the insemination as done " +
        'and books its pregnancy check.' +
        (upload ? ' It has no proof photo: if the Mait has sent one, upload it first.' : '');
    } else if (upload && force) {
      note =
        'This capture never got its proof photo. If the Mait has sent it another way, upload ' +
        'it here — the record keeps it as its proof and the capture can then be completed. ' +
        'Complete without photo only when no photo will ever come: that records the ' +
        "insemination with no evidence, still deducts the straw from the Mait's stock and " +
        'books the pregnancy check.';
    } else if (upload) {
      note =
        'This capture never got its proof photo. If the Mait has sent it another way, upload ' +
        'it here — the record keeps it as its proof and the capture moves on to its payment.';
    } else {
      // A member capture with its photo whose deduction was never recorded: the force close
      // records it, so nothing is being waived.
      note =
        'This member capture has its proof photo but was never closed. Completing it here ' +
        "records the deduction, deducts the straw from the Mait's stock, records the " +
        'insemination as done and books its pregnancy check.';
    }
    $('#office-action-note').text(note);
  }

  /** The force button's words: it only waives the photo when there is none to keep. */
  function forceLabel(event) {
    return event && event.ai_photo_url ? 'Complete this event' : 'Complete without photo';
  }

  /**
   * Complete a stuck member capture from the office — the same thing the handset would do,
   * barred to the Mait's own screen on purpose. One deliberate confirm, because it moves
   * inventory. On success the event is re-read: it now reads Completed, the trail gains its
   * closing lines, and the panel hides itself.
   */
  function runComplete(id) {
    if (
      !window.confirm(
        'Complete event ' +
          id +
          "? This deducts the straw from the Mait's stock, records the insemination as done " +
          'and books its pregnancy check.'
      )
    ) {
      return;
    }

    const $btn = $('#office-complete');
    $btn.prop('disabled', true).text('Completing…');

    MaitAI.api
      .officeCompleteAiEvent(id)
      .done(function () {
        load(id, 'Event ' + id + ' completed.');
      })
      .fail(function (problem) {
        $btn.prop('disabled', false).text('Complete this event');
        MaitAI.shell.alert(problem.detail);
      });
  }

  /**
   * Complete a capture WITHOUT its proof photo — the deliberate no-proof close.
   *
   * The graver sibling of runComplete: a stronger confirm that names what is being waived,
   * because the record will carry no evidence photo. Same success path — the event is re-read
   * and reads Completed, and the panel hides itself.
   */
  function runForce(id) {
    const hasPhoto = !!(current && current.ai_photo_url);
    const question = hasPhoto
      ? 'Complete event ' +
        id +
        "? This records the deduction, deducts the straw from the Mait's stock, records the " +
        'insemination as done and books its pregnancy check.'
      : 'Complete event ' +
        id +
        ' WITHOUT a proof photo? This records the insemination with no photo evidence, ' +
        "deducts the straw from the Mait's stock and books the pregnancy check. Do this only " +
        'when the photo can never come from the phone.';
    if (!window.confirm(question)) {
      return;
    }

    const $btn = $('#office-force');
    $btn.prop('disabled', true).text('Completing…');
    $('#office-upload').prop('disabled', true);

    MaitAI.api
      .forceCompleteAiEvent(id)
      .done(function () {
        load(id, 'Event ' + id + (hasPhoto ? ' completed.' : ' completed without a photo.'));
      })
      .fail(function (problem) {
        $btn.prop('disabled', false).text(forceLabel(current));
        $('#office-upload').prop('disabled', false);
        MaitAI.shell.alert(problem.detail);
      });
  }

  /**
   * Upload the proof photo the office was sent for a capture that never got one.
   *
   * Opened by the button through the visually hidden file input; the chosen file is checked
   * here (an image, under 8 MB), then one confirm that names the file and says the photo is
   * final, because the server never replaces a photo once it is on file. On success the event
   * is re-read: the proof card shows the photo, the trail gains its "uploaded by the office"
   * line, and the panel redraws for what is left — usually "Complete this event".
   */
  function runUpload(id, file) {
    if (!file) {
      return;
    }
    if (file.type && file.type.indexOf('image/') !== 0) {
      MaitAI.shell.alert('"' + file.name + '" is not a photo. Choose a JPEG, PNG or HEIC image.');
      return;
    }
    if (file.size > MAX_PHOTO_BYTES) {
      MaitAI.shell.alert(
        'The photo is ' +
          Math.floor(file.size / 1024 / 1024) +
          ' MB. Keep it under ' +
          MAX_PHOTO_BYTES / 1024 / 1024 +
          ' MB.'
      );
      return;
    }
    if (
      !window.confirm(
        'Upload "' +
          file.name +
          '" as the AI proof photo for event ' +
          id +
          "? It is kept as this record's evidence and cannot be replaced afterwards. The " +
          'insemination keeps the time the Mait recorded, and no location is added.'
      )
    ) {
      return;
    }

    const $btn = $('#office-upload');
    const $label = $btn.find('.office-upload__label');
    $btn.prop('disabled', true);
    $label.text('Uploading…');
    $('#office-force, #office-complete').prop('disabled', true);

    MaitAI.api
      .uploadOfficeAiEventPhoto(id, file)
      .done(function (event) {
        // Re-enabled before the redraw: the panel may show these again for the next step.
        $('#office-force, #office-complete').prop('disabled', false);
        $btn.prop('disabled', false);
        $label.text('Upload proof photo');
        const next =
          event && event.owner_type === 'member' && canComplete ? ' It can now be completed.' : '';
        load(id, 'Proof photo uploaded for event ' + id + '.' + next);
      })
      .fail(function (problem) {
        $btn.prop('disabled', false);
        $label.text('Upload proof photo');
        $('#office-force, #office-complete').prop('disabled', false);
        const photoErrors = problem.errors && problem.errors.photo;
        MaitAI.shell.alert(photoErrors && photoErrors.length ? photoErrors[0] : problem.detail);
      });
  }

  /**
   * Read the event and its trail and render both, with an optional success line.
   *
   * The one place the page loads from, so the boot and a completion land in exactly the same
   * rendered state — `flash` is the only thing a completion adds.
   */
  function load(id, flash) {
    MaitAI.shell.clearAlert();
    MaitAI.api
      .aiEvent(id)
      .done(function (event) {
        renderSummary(event);
        if (flash) {
          MaitAI.shell.alert(flash, 'good');
        }
        MaitAI.api
          .aiEventTimeline(id)
          .done(function (entries) {
            renderTrail(entries, event);
          })
          .fail(function () {
            $('#trail').html('<li class="trail__step">The trail could not be loaded.</li>');
          });
      })
      .fail(function (problem) {
        MaitAI.shell.alert(
          problem.status === 404 ? 'No such event, or it is outside your scope.' : problem.detail
        );
      });
  }

  function renderSummary(event) {
    $('#event-title').text('Event ' + event.id + ' · ' + event.owner_name);
    $('#event-meta').text(
      [
        event.mpp_code + ' ' + event.mpp_name,
        'Mait ' + event.mait_name + ' (' + event.mait_code + ')',
      ].join(' · ')
    );

    /* The tile leads with the doses rather than the number, because that is what the flask is
       short of: an insemination on a difficult animal takes two straws, and a tile reading one
       number said nothing about the second. The number itself stays underneath, where it is
       still the thing a depot slip is checked against. */
    const doses = event.doses || 1;
    $('#straw-no').text(doses === 1 ? '1 dose' : doses + ' doses');
    $('#straw-foot').text(
      [
        event.semen_breed || event.breed,
        event.straw_unique_no || 'no number read',
        event.status === 'completed'
          ? event.stock_deducted === false
            ? 'closed without a deduction'
            : 'deducted'
          : 'held, not yet deducted',
      ].join(' · ')
    );

    // Money is green once it is verified and yellow while it is not, the same way the
    // dashboard's Pending payments card is yellow. A failed payment is the one thing on this
    // screen that needs someone to act, so it goes red.
    const payment = event.payment;
    $('#payment-amount').text(payment ? ui.money(payment.amount) : 'None yet');
    $('#payment-foot').text(
      payment ? payment.mode_display + ' · ' + payment.status_display : 'Payment is taken at step 6'
    );
    tone(
      $('#payment-tile'),
      !payment ? null : payment.status === 'failed' ? 'bad' : payment.is_verified ? 'good' : 'warn'
    );

    if (event.gps_lat && event.gps_lng) {
      $('#gps-value').text(
        Number(event.gps_lat).toFixed(4) + ', ' + Number(event.gps_lng).toFixed(4)
      );
      $('#gps-foot').text('Recorded on the device at capture');
    } else {
      // The tile's own tint carries this now, so the value keeps the tile's ink.
      tone($('#gps-tile'), 'warn');
      $('#gps-value').text('—');
      $('#gps-foot').text('No location recorded yet');
    }

    const statusTone = STATUS_TONE[event.status];
    $('#status-value').html(ui.pill(event.status_display, statusTone));
    $('#status-foot').text(
      event.completed_at
        ? 'Completed ' + ui.dateTime(event.completed_at)
        : 'Started ' + ui.dateTime(event.created_at)
    );
    tone($('#status-tile'), statusTone);
    $('#status-icon').html(MaitAI.shell.icon(TONE_ICON[statusTone] || 'info'));

    renderOwner(event);
    renderUsed(event);
    renderChain(event);
    renderProof(event);
    renderAnimal(event);
    renderMap(event);
    renderAction(event);
  }

  /**
   * Who the event was for, and the animal it was on.
   *
   * The screen used to name the farmer only in its title, which read as "details missing" for
   * a non-member — the very farmer with no SAP record to fall back on. So the facts she
   * registered with are laid out here: her number, her father/husband, her Aadhaar (masked,
   * the full number stays behind the logged per-record read), and whether a card photo is on
   * file. The animal's ear tag sits alongside, since a member can own several of one breed and
   * the tag is the only thing that tells the event's animal from the rest.
   */
  function renderOwner(event) {
    const owner = event.owner_detail || {};
    const isNonMember = event.owner_type === 'non_member' || owner.type === 'non_member';
    $('#owner-kind').text(isNonMember ? 'Non-member' : 'Member');

    const animalEarTag = event.ear_tag_no
      ? ui.escapeHtml(event.ear_tag_no)
      : '<span class="facts__none">No ear tag recorded</span>';

    // Aadhaar is shown only when there is one: a blank masked value read as "missing" when the
    // truth was that none was captured, which for a member is normal.
    const aadhaar = owner.has_aadhar
      ? ui.escapeHtml(owner.aadhar_masked || '••••') +
        (isNonMember && owner.has_aadhar_image
          ? ' <span class="facts__tag">card on file</span>'
          : '')
      : '<span class="facts__none">Not recorded</span>';

    const rows = [
      ['Name', ui.escapeHtml(owner.name || event.owner_name || '—')],
      isNonMember
        ? ['Membership', '<span class="facts__none">Non-member — no SAP record</span>']
        : ['Member code', ui.escapeHtml(owner.code || event.member_code || '—')],
      [
        'Mobile',
        owner.mobile_no
          ? ui.escapeHtml(owner.mobile_no)
          : '<span class="facts__none">Not recorded</span>',
      ],
    ];

    const parentage = owner.father_husband_name
      ? ui.escapeHtml(owner.father_husband_name) +
        (owner.relation
          ? ' <span class="facts__tag">' + ui.escapeHtml(owner.relation) + '</span>'
          : '')
      : '';
    // Her other member codes — the same SAP vendor at another MPP. Recorded under her old
    // code, this event names a code nobody uses any more; under the new one, it hides that she
    // has a history. Either way the other code is named, linked to her record under it.
    if (!isNonMember && event.sap_vendor_code) {
      rows.push(['SAP vendor', ui.escapeHtml(event.sap_vendor_code)]);
    }
    (event.other_member_codes || []).forEach(function (other) {
      rows.push([
        other.current ? 'Current code' : 'Earlier code',
        '<a href="member.html?code=' +
          encodeURIComponent(other.member_code) +
          '">' +
          ui.escapeHtml(other.member_code) +
          '</a> <span class="facts__tag">' +
          ui.escapeHtml(other.mpp_name || other.mpp_code || '') +
          '</span>',
      ]);
    });
    if (parentage) {
      rows.push(['Father / husband', parentage]);
    }
    if (isNonMember && owner.address) {
      rows.push(['Address', ui.escapeHtml(owner.address)]);
    }
    rows.push(['Aadhaar', aadhaar]);
    rows.push(['Animal', ui.escapeHtml(animalCell(event))]);
    rows.push(['Ear tag', animalEarTag]);
    // When she was first put on record — the registration this insemination was recorded
    // against. A fact that lives nowhere else on the screen, and the portrait below the proof
    // photo is the rest of that same record.
    const animal = event.animal_detail || {};
    if (animal.registered_at) {
      rows.push(['Registered', ui.escapeHtml(ui.date(animal.registered_at))]);
    }

    $('#owner').html(
      rows
        .map(function (pair) {
          return (
            '<div class="facts__row">' +
            '<dt class="facts__key">' +
            pair[0] +
            '</dt>' +
            '<dd class="facts__val">' +
            pair[1] +
            '</dd>' +
            '</div>'
          );
        })
        .join('')
    );
  }

  /** "Cow · Gir" — the animal's species and breed by name, read off the event. */
  function animalCell(event) {
    const type = event.animal_type === 'BUFF' ? 'Buffalo' : 'Cow';
    return type + ' · ' + (MaitAI.api.breedName(event.breed) || '—');
  }

  /**
   * The pregnancy checks this insemination booked.
   *
   * Ninety days after the straw somebody has to find out whether it took, and until that
   * happens the record says what was sold rather than what it achieved. Rendered as a chain
   * rather than a single verdict because an unsure result books another check three weeks
   * out: an event whose second check came back pregnant did not fail, and a screen showing
   * only the latest row would make it look like it had.
   *
   * Detail only — the list endpoint does not carry this, so an event page reached before the
   * API was extended simply shows the open-check line rather than breaking.
   */
  function renderChain(event) {
    const checks = event.pregnancy_checks || [];
    const $list = $('#chain').empty();

    if (!checks.length) {
      $('<li>')
        .addClass('chain__none')
        // Said precisely: a completed event with no check is a booking that failed, whereas
        // an unfinished one was never due a check at all, and the two want different people.
        .text(
          event.status === 'completed'
            ? 'No check was booked for this insemination.'
            : 'A check is booked ninety days after the event completes.'
        )
        .appendTo($list);
      return;
    }

    checks.forEach(function (check) {
      const recorded = !!check.outcome;
      const tone = recorded ? OUTCOME_TONE[check.outcome] || 'info' : null;
      const late = !recorded && check.days_until < 0;

      const label = recorded
        ? check.outcome_display
        : late
          ? Math.abs(check.days_until) + ' days overdue'
          : 'Due in ' + check.days_until + ' days';

      const meta = recorded
        ? 'Checked ' + ui.dateTime(check.checked_at)
        : 'Due ' + ui.date(check.due_on);

      $('<li>')
        .addClass('chain__step')
        .toggleClass('chain__step--open', !recorded)
        .toggleClass('chain__step--late', late)
        .append(
          $('<span>')
            .addClass('chain__badge')
            .html(ui.pill(label, tone || 'warn'))
        )
        .append(
          $('<span>')
            .addClass('chain__body')
            .append($('<span>').addClass('chain__meta').text(meta))
            .append(
              check.calving_due_on
                ? // Counted from the insemination and never recomputed — a Mait who checked
                  // late must not move a farmer's calving month with them.
                  $('<span>')
                    .addClass('chain__calving')
                    .text('Calving due ' + ui.date(check.calving_due_on))
                : null
            )
            .append(check.note ? $('<span>').addClass('chain__note').text(check.note) : null)
        )
        .appendTo($list);
    });
  }

  /**
   * Everything that came off the Mait's stock for this event.
   *
   * The semen first, because it is what the event is; then the sheaths and the gloves, which
   * are what a month-end count actually goes missing on. An event captured before the app
   * asked for consumables has none, and the panel says that rather than pretending the visit
   * used nothing.
   */
  function renderUsed(event) {
    const doses = event.doses || 1;
    // The semen by its name, not the code stored on the event — a sexed breed's code reads
    // "GAUSORT SEMEN SAHIWAL" where its name is "SAHIWAL SEX SORTED SEMEN".
    const breed = MaitAI.api.breedName(event.semen_breed || event.breed) || 'Semen';

    const rows = [
      {
        name: breed,
        meta: event.straw_unique_no ? 'Straw ' + event.straw_unique_no : 'By breed, no number read',
        qty: doses === 1 ? '1 dose' : doses + ' doses',
      },
    ];

    (event.consumables || []).forEach(function (line) {
      rows.push({
        name: line.name,
        meta: line.code,
        qty: line.qty + ' ' + line.unit + (line.qty === 1 ? '' : 's'),
      });
    });

    const $list = $('#used').empty();
    rows.forEach(function (row) {
      $('<li>')
        .addClass('used__row')
        .append(
          $('<span>')
            .addClass('used__name')
            .text(row.name)
            .append($('<span>').addClass('used__meta').text(row.meta))
        )
        .append($('<span>').addClass('used__qty').text(row.qty))
        .appendTo($list);
    });

    if (!(event.consumables || []).length) {
      $('<li>')
        .addClass('used__none')
        .text('No consumables recorded against this event.')
        .appendTo($list);
    }
  }

  /**
   * The proof photo, or an honest statement that there is not one.
   *
   * `ai_photo_url` is root-relative, and on the development path the portal is not served from
   * the API's origin — so this goes through `api.mediaUrl()` rather than into `src` as it
   * comes. The `error` handler covers the rest: a photo whose file has gone from the bucket
   * should say so in words, not leave the browser's broken-image glyph on a dark box.
   */
  function renderProof(event) {
    const src = MaitAI.api.mediaUrl(event.ai_photo_url);
    if (!src) {
      $('#proof-empty-text').text('No photo yet — the event is at ' + event.status_display);
      $('#proof-caption').text('AI proof photo — nothing captured yet');
      return;
    }

    const stamp = event.performed_at || event.created_at;
    $('#proof-caption').text('AI proof photo · captured ' + ui.dateTime(stamp));

    const alt = 'AI proof photo for event ' + event.id;

    $('<img>')
      .addClass('proof__image')
      .attr('alt', alt)
      // Announced as a button, because it is one. Without this a keyboard reaches the photo
      // and finds nothing to press, and a screen reader calls the only interactive thing on
      // the card an image.
      .attr({ role: 'button', tabindex: 0, title: 'Open the full photo' })
      .on('load', function () {
        $('#proof-frame').empty().append(this);
      })
      .on('error', function () {
        $('#proof-empty-text').text('The photo could not be loaded');
        $('#proof-caption').text('AI proof photo · captured ' + ui.dateTime(stamp) + ' · missing');
      })
      .attr('src', src);

    bindLightbox($('#proof-frame'), src, alt, $('#proof-caption').text());
  }

  /**
   * The animal's registration portrait, beside the proof photo.
   *
   * A different photograph from the proof above it: the proof is evidence that this animal was
   * served here and now, while this is the picture the Mait took to recognise her by on the
   * next visit (SRS §6.3 step 3). It carries the registration's own facts in its caption —
   * species, breed, ear tag and the day she was put on record — because that is the record the
   * photo belongs to, and the one the summary row can never show.
   *
   * `animal_detail` is a detail-only field; an event page reached before the API carried it
   * simply shows the empty state rather than breaking.
   */
  function renderAnimal(event) {
    const animal = event.animal_detail || {};

    const type = animal.animal_type_display || (event.animal_type === 'BUFF' ? 'Buffalo' : 'Cow');
    const facts = [type];
    if (animal.breed || event.breed) {
      facts.push(MaitAI.api.breedName(animal.breed || event.breed));
    }
    if (animal.ear_tag_no) {
      facts.push('tag ' + animal.ear_tag_no);
    }
    if (animal.registered_at) {
      facts.push('registered ' + ui.date(animal.registered_at));
    }
    const caption = facts.join(' · ');

    const src = MaitAI.api.mediaUrl(animal.photo_url);
    if (!src) {
      $('#animal-empty-text').text('No photo was taken when she was registered');
      $('#animal-caption').text(caption || 'Animal registered for this insemination');
      return;
    }

    $('#animal-caption').text(caption);
    const alt = 'Registration photo of the animal for event ' + event.id;

    $('<img>')
      .addClass('proof__image')
      .attr('alt', alt)
      .attr({ role: 'button', tabindex: 0, title: 'Open the full photo' })
      .on('load', function () {
        $('#animal-frame').empty().append(this);
      })
      .on('error', function () {
        $('#animal-empty-text').text('The registration photo could not be loaded');
      })
      .attr('src', src);

    bindLightbox($('#animal-frame'), src, alt, caption);
  }

  /**
   * The photo, full size.
   *
   * The card is a preview — bounded, so a portrait handset photo cannot push the audit trail
   * beside it off the screen. But a dispute is settled on what is *in* the photograph, and an
   * ear tag at preview size is not something anybody should be asked to identify. So the card
   * opens.
   *
   * The viewer itself is `assets/js/lightbox.js`, shared with the non-member record. This
   * screen used to carry its own copy of the dialog, its markup and the backdrop hit-testing,
   * which is a lot of fiddly behaviour to keep identical in two places by hand — and the
   * moment a second screen wanted it, they had already started to differ.
   *
   * Delegated from the frame rather than bound to the image, because the image is replaced
   * whenever the event reloads and a handler bound to the old element would go with it.
   */
  function bindLightbox($frame, src, alt, caption) {
    const open = function () {
      MaitAI.lightbox.open([{ src: src, alt: alt, caption: caption }], 0);
    };

    $frame
      .off('click.lightbox keydown.lightbox')
      .on('click.lightbox', '.proof__image', open)
      .on('keydown.lightbox', '.proof__image', function (e) {
        // Enter and Space, the two keys a button answers to.
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          open();
        }
      });
  }

  /**
   * The map, pinned to where the event was captured.
   *
   * `maps.google.com/maps?q=…&output=embed` rather than the Embed API: it takes no key, so
   * the pin is on the card on every deployment from the moment this ships, including this
   * one. It is Google's long-standing keyless embed and not part of the documented Embed API
   * — if it is ever withdrawn, the replacement is the same URL with `/maps/embed/v1/place`
   * and a key, and only the string below changes.
   *
   * Framed, not scripted. This page renders member PII and README.md forbids third-party
   * script on it; a cross-origin frame cannot read this document. The sandbox withholds
   * `allow-top-navigation`, so the framed page cannot move the operator off the portal.
   *
   * `q=lat,lng` is what drops the marker on the point. Without it the same map draws centred
   * on the village with nothing marked, which answers a different question.
   */
  function renderMap(event) {
    if (!event.gps_lat || !event.gps_lng) {
      $('#map-foot').text('No location was recorded for this event');
      return;
    }

    const lat = Number(event.gps_lat);
    const lng = Number(event.gps_lng);
    const point = lat + ',' + lng;

    // The figures stay under the map: a pin shows roughly where, and a dispute is settled on
    // exactly where.
    $('#map-foot').text(
      lat.toFixed(4) + '° N, ' + lng.toFixed(4) + '° E · recorded by the handset at capture'
    );

    const frame = $('<iframe>')
      .addClass('map__embed')
      .attr({
        title: 'Map of where event ' + event.id + ' was captured',
        loading: 'lazy',
        sandbox: 'allow-scripts allow-same-origin allow-popups allow-forms',
        src: 'https://maps.google.com/maps?q=' + encodeURIComponent(point) + '&z=17&output=embed',
      });

    // Stretched over the frame, because a click landing inside a cross-origin iframe belongs
    // to that document and this one never hears about it. It does mean the embedded map no
    // longer pans under the cursor — the card is a way through to the real thing rather than
    // a map to work in, which is what a 200px window on a village is useful for anyway.
    const open = $('<a>')
      .addClass('map__open')
      .attr({
        href: 'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(point),
        target: '_blank',
        rel: 'noopener noreferrer',
        'aria-label': 'Open ' + point + ' in Google Maps in a new tab',
      })
      .append($('<span>').addClass('map__hint').text('Open in Google Maps ↗'));

    $('#map').addClass('proof__frame--live').empty().append(frame, open);
  }

  function renderTrail(entries, event) {
    if (!entries.length) {
      $('#trail').html('<li class="trail__step">Nothing recorded yet.</li>');
      return;
    }

    const steps = entries.map(function (entry) {
      return (
        '<li class="trail__step">' +
        '<span class="trail__label">' +
        ui.escapeHtml(entry.note || entry.to_status) +
        '</span>' +
        '<span class="trail__meta">' +
        ui.dateTime(entry.created_at) +
        (entry.actor_name ? ' · ' + ui.escapeHtml(entry.actor_name) : '') +
        '</span>' +
        '</li>'
      );
    });

    // What the event is waiting for, spelled out. A trail that simply stops leaves the
    // operator to work out whether it is finished or stuck.
    if (event.status !== 'completed' && event.status !== 'cancelled') {
      steps.push(
        '<li class="trail__step trail__step--pending">' +
          '<span class="trail__label">Waiting</span>' +
          '<span class="trail__meta">' +
          ui.escapeHtml(nextStep(event.status)) +
          '</span></li>'
      );
    }

    $('#trail').html(steps.join(''));
  }

  function nextStep(status) {
    return (
      {
        draft: 'The Mait has not scanned a straw yet',
        straw_verified: 'Waiting on the proof photo',
        photo_captured: 'Waiting on payment to be initiated',
        payment_pending: 'Waiting on the payment to be verified',
      }[status] || 'No further action recorded'
    );
  }

  $(function () {
    if (!MaitAI.shell.requireSession()) {
      return;
    }
    MaitAI.shell.mount();

    const id = eventId();
    if (!id) {
      MaitAI.shell.alert('No event was named in the address.');
      return;
    }

    // Whether this operator may complete, decided once. The button lives in the DOM hidden, so
    // it is bound here and revealed by renderAction only on an event the office could close.
    canComplete = readCanComplete();
    $('#office-complete').on('click', function () {
      runComplete(id);
    });
    $('#office-force').on('click', function () {
      runForce(id);
    });
    // The upload button opens the hidden picker; the picker's change runs the upload. The
    // input is cleared at once, so choosing the same file again after a refusal still fires.
    $('#office-upload').on('click', function () {
      $('#office-photo-file').trigger('click');
    });
    $('#office-photo-file').on('change', function () {
      const file = this.files && this.files[0];
      $(this).val('');
      runUpload(id, file);
    });

    // Warm the breed-name cache first so the semen and the animal's breed render by name, not
    // by code; `always`, so the event still loads if the breed list cannot be fetched.
    MaitAI.api.loadBreedNames().always(function () {
      load(id);
    });
  });
})(window.MaitAI, jQuery);
