/**
 * The portal shell: sidebar, active state, account menu, exceptions badge.
 *
 * Rendered from one list rather than copied into seventeen HTML files. A nav duplicated
 * across that many pages drifts within a week — a link is added to twelve of them, renamed on
 * three, and the one page that still says the old thing is the one someone reports as broken.
 *
 * Usage: give the page `<div class="shell" data-page="ai-events">` and include this script.
 */

window.MaitAI = window.MaitAI || {};

(function (MaitAI, $) {
  'use strict';

  /**
   * Icons as inline SVG paths, drawn in `currentColor`.
   *
   * No icon font and no sprite sheet: twelve glyphs do not justify another asset on a page
   * that must not load anything third-party, and inline paths inherit the link's colour for
   * free — including when it becomes the active green pill.
   */
  const ICONS = {
    dashboard: 'M3 3h7v7H3zM14 3h7v4h-7zM14 11h7v10h-7zM3 14h7v7H3z',
    uploads: 'M12 16V4m0 0L7 9m5-5 5 5M4 20h16',
    'ai-events': 'M8 3h8v4H8zM5 7h14v14H5zM9 12h6M9 16h4',
    /* A photo under a magnifier: the proof-photo evidence being inspected. Not the AI-events
       form-card above it and not the Audit log's shield — this is the one screen about looking
       hard at a picture to decide whether to trust it. */
    verification: 'M4 5h11v9H4zM4 11l3-3 2.5 2.5L13 7M8 8h.01M15.5 15a3 3 0 1 0 .01 0M21 21l-3-3',
    /* A bell: these are the calls the CRM desk raises for a Mait — a notification waiting to
       be acted on, not a record of an insemination, so it reads apart from the AI-events book
       above it. */
    'ai-service-requests': 'M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.5 21a2 2 0 0 0 3 0',
    maits: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8M5 21a7 7 0 0 1 14 0',
    mpps: 'M4 21V9l8-5 8 5v12M9 21v-6h6v6',
    assignments: 'M12 21s7-5.3 7-11a7 7 0 1 0-14 0c0 5.7 7 11 7 11M12 10h.01',
    members:
      'M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6M3 20a6 6 0 0 1 12 0M17 11a3 3 0 1 0 0-6M21 20a6 6 0 0 0-4-5.6',
    /* An identity card with a face on it. Members are a roster — two people — because they
       arrive from SAP in their thousands. A non-member arrives one at a time, in a yard, and
       what makes her a record at all is the card the Mait photographed: that is the honest
       glyph for the section, and it cannot be mistaken for the two-person one above it. */
    'non-members':
      'M3 5h18v14H3zM8.5 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4M5.5 16.5a3 3 0 0 1 6 0M14.5 10h4M14.5 13.5h3',
    inventory: 'M3 7l9-4 9 4v10l-9 4-9-4zM3 7l9 4 9-4M12 11v10',
    products: 'M4 6h16M4 12h16M4 18h10M18 16v5M15.5 18.5h5',
    /* A price tag: the one section that is about money rather than about things or people. */
    rates: 'M20.6 13.4 12 22l-9-9V3h10zM7.5 7.5h.01',
    indents: 'M6 3h9l5 5v13H6zM14 3v6h6M9 13h7M9 17h5',
    /* A shopfront with an awning. A store is a counter somebody stands behind, which is what
       separates it from Inventory's box of stock and from the MPP pin beside it. */
    stores:
      'M3 9l2-5h14l2 5M3 9h18M3 9a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0M5 12v8h14v-8M10 20v-5h4v5',
    leaderboard: 'M4 20V10M10 20V4M16 20v-7M22 20H2',
    /* A booked visit, not a medical glyph. Pregnancy diagnosis is a round somebody walks
       on a date — the section is about whether the visit happened, so it is a calendar
       with a tick in it rather than a stethoscope, which would read as the whole of
       animal health. */
    pregnancy: 'M4 5h16v16H4zM4 9h16M8 3v4M16 3v4M9.5 14.5l2 2 3.5-4',
    exceptions: 'M12 3 2 20h20zM12 9v5M12 17.5v.5',
    reports: 'M6 3h9l5 5v13H6zM14 3v6h6M9 14h7M9 18h7',
    /* A spreadsheet grid. The SUGAM export is a fixed-column workbook the dairy's own system
       reads back, so its glyph is a table of cells rather than Reports' sheet of paper — the
       two sit together in the sidebar and must not read as the same thing. */
    sugam: 'M4 4h16v16H4zM4 10h16M4 16h16M10 4v16M15 4v16',
    /* A banknote with a rupee on it. Reports is a document glyph and this is not another
       document: it is the one screen in the portal where the output is money leaving the
       dairy, and it has to be impossible to confuse with the export beside it. */
    'mait-payment': 'M2 6h20v12H2zM6.5 9.5h5.5M6.5 12h5.5M11 9.5c0 2.2-1.5 2.5-4.5 2.5l4.5 3.5',
    users: 'M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7M2 20a7 7 0 0 1 14 0M18 8v6M15 11h6',
    /* A key. A login code is exactly that — a way in handed across — and the only glyph in the
       sidebar that is about getting into an account rather than about what is in one. */
    'super-otp':
      'M15 3a6 6 0 1 1-5.6 8.2L3 17.6V21h3.4l.8-.8V18h2.2l.8-.8v-2.2h2.2l1-1A6 6 0 0 1 15 3zM16.5 7.5h.01',
    /* A message passing down a line of stations to a phone. Not the key above it: this is not
       a way in, it is the road a code travels and where on it the code was lost. */
    'otp-pipeline':
      'M3 12h4M10 12h4M17 12h4M5 12a2 2 0 1 0 0 .01M12 12a2 2 0 1 0 0 .01M19 12a2 2 0 1 0 0 .01M8 6h8l-2-2M16 18H8l2 2',
    /* A map divided into areas. Not the MPP pin and not the Assignment pin — both of those
       say "a place", and a zone is the line drawn around several of them. */
    zones: 'M3 6l6-3 6 3 6-3v15l-6 3-6-3-6 3zM9 3v15M15 6v15',
    /* A shield with a tick. Not a document glyph — Reports and Mait payment already own
       that shape, and this is not another thing to read: it is the record that says what
       everybody did, including who opened a farmer's identity card. */
    logs: 'M12 3l8 4v5c0 5-3.4 8.3-8 9.5-4.6-1.2-8-4.5-8-9.5V7zM9 12l2 2 4-4',

    /* A database cylinder with a download arrow dropping from it: a whole-system copy taken off
       the server and kept. It is the one sidebar section that is a thing to *do* rather than a
       place to read, so the glyph carries the arrow the reading sections do not. */
    backup:
      'M20 7c0 1.4-3.6 2.5-8 2.5S4 8.4 4 7s3.6-2.5 8-2.5S20 5.6 20 7M4 7v5c0 1.3 3.2 2.3 7.3 2.5M20 7v3.5M12 14v7M12 21l-3-3M12 21l3-3',

    /* A balance/scales: the SUGAM Compiler weighs each member's demand against the milk money
       the dairy can deduct. Distinct from the SUGAM export's grid and Reports' sheet. */
    'sugam-compile': 'M12 3v18M6 21h12M7 7h10M7 7l-3.5 6a3 3 0 0 0 7 0zM17 7l-3.5 6a3 3 0 0 0 7 0z',
    /* An invoice/receipt with lines and a torn foot: the SAP Sale Generator turns the demand
       into the sales-order files SAP reads back. Not Reports' plain sheet, not Indents' doc. */
    'sap-sale': 'M6 3h12v18l-2.5-1.5L13 21l-2.5-1.5L8 21l-2.5-1.5L6 21zM9 7h6M9 11h6M9 15h4',
    /* Two columns joined by links: the mapping that ties each demand product to its SAP
       material code. Distinct from the invoice beside it and the SUGAM grid. */
    'sap-mappings': 'M4 6h5v4H4zM15 6h5v4h-5zM4 14h5v4H4zM15 14h5v4h-5zM9 8h6M9 16h6M17 10v4',

    /* Not sidebar sections: the filter bar's magnifier and the four notice tones. */
    search: 'M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14M20 20l-4.3-4.3',
    /* Waiting, as opposed to wrong. The dashboard already draws this one for "Lifetime"; an
       event still moving through the flow needs it too, and a warning triangle would say the
       event had gone wrong rather than that it had not finished. */
    clock: 'M3 12a9 9 0 1 0 2.6-6.4L3 8M3 3v5h5M12 7.5V12l3.5 2',
    info: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18M12 11v5.5M12 7.5v.5',
    warn: 'M12 3 2 20h20zM12 9v5M12 17.5v.5',
    bad: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18M9 9l6 6M15 9l-6 6',
    good: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18M8 12.5l2.5 2.5L16 9.5',
  };

  /* Which glyph a notice gets, by the tone modifier already on it. */
  const NOTICE_ICON = { 'notice--warn': 'warn', 'notice--bad': 'bad', 'notice--good': 'good' };

  /* Order is the order they appear. `key` matches the page's data-page attribute. */
  const SECTIONS = [
    { key: 'dashboard', label: 'Dashboard', href: 'index.html' },
    { key: 'uploads', label: 'SAP upload', href: 'uploads.html' },
    // Values a SUGAM demand against the rate master and each member's milk money, flags who is
    // over budget and recommends what to drop. Rides the SAP-upload grant (same `uploads`
    // section the compile endpoint gates on) rather than needing a portal section of its own.
    {
      key: 'sugam-compile',
      label: 'SUGAM Compiler',
      href: 'sugam-compile.html',
      section: 'uploads',
    },
    // Turns the SUGAM demand + member master into the SAP sales-order upload files (Cattle Feed
    // / Ghee / AI), the way the shwetdhara project does. Rides the SAP-upload grant.
    { key: 'sap-sale', label: 'SAP Sale Generator', href: 'sap-sale.html', section: 'uploads' },
    // The product -> SAP material mappings the generator reads. Lives beside it, same grant.
    { key: 'sap-mappings', label: 'SAP Mappings', href: 'sap-mappings.html', section: 'uploads' },
    { key: 'ai-events', label: 'AI events', href: 'ai-events.html' },
    // The CRM desk's AI service requests. Read through the AI-events grant rather than a portal
    // section of its own (the same ride SUGAM takes on Reports), so an admin who can see
    // inseminations can see the calls that ask for them — no new section to provision.
    {
      key: 'ai-service-requests',
      label: 'AI service requests',
      href: 'ai-service-requests.html',
      section: 'ai-events',
    },
    // Directly under AI events: the fraud-monitoring desk that reviews the proof photos those
    // events carry — duplicates, suspicious captures, GPS anomalies — and records a verdict. Its
    // own `verification` grant, not a ride on the AI-events section: reading inseminations and
    // judging a Mait's evidence are different jobs, and the verdict can feed a pay decision.
    { key: 'verification', label: 'AI verification', href: 'verification.html' },
    { key: 'maits', label: 'Maits', href: 'maits.html' },
    { key: 'mpps', label: 'MPPs', href: 'mpps.html' },
    { key: 'assignments', label: 'Assignment', href: 'assignments.html' },
    { key: 'members', label: 'Members', href: 'members.html' },
    // Directly under Members: they are the same question — who is this farmer — answered from
    // two different rosters, and a Mait's field registrations belong beside the SAP master
    // rather than filed among the operational screens further down.
    { key: 'non-members', label: 'Non-members', href: 'non-members.html' },
    { key: 'inventory', label: 'Inventory', href: 'inventory.html' },
    { key: 'products', label: 'Products', href: 'products.html' },
    { key: 'rates', label: 'Rates', href: 'rates.html' },
    { key: 'indents', label: 'Indents', href: 'indents.html' },
    // Directly under Indents, because a store is where an approved indent goes next: which
    // depot serves which BMC/MCCs, and who stands behind its counter to hand the stock over.
    { key: 'stores', label: 'Stores', href: 'stores.html' },
    { key: 'leaderboard', label: 'Leaderboard', href: 'leaderboard.html' },
    // After the leaderboard and before the exception queues: it is the other half of how
    // a Mait is judged. The leaderboard counts what was sold, this counts what it
    // achieved, and reading one without the other is how volume gets rewarded on its own.
    { key: 'pregnancy', label: 'Pregnancy', href: 'pregnancy.html' },
    { key: 'exceptions', label: 'Exceptions', href: 'exceptions.html', badge: true },
    { key: 'reports', label: 'Reports', href: 'reports.html' },
    // Directly under Reports, and gated by the same section: it is another `/reports/` export,
    // the dairy's SUGAM demand workbook, so an account that may pull the AI-event report may
    // pull this one. `section` points the sidebar's permission check at Reports rather than at a
    // `sugam` grant that does not exist — the page is new, the right to reach it is not.
    { key: 'sugam', label: 'Download SUGAM Format', href: 'sugam.html', section: 'reports' },
    // Directly under Reports, because it is one: the month's payout, previewed and taken
    // away as the workbook the office already reads. Its own section rather than a corner
    // of that one, because the file leaves the building with bank account numbers on it
    // and the account allowed to produce it is not automatically the account allowed to
    // pull an AI-event export.
    { key: 'mait-payment', label: 'Mait payment', href: 'mait-payment.html' },
    { key: 'users', label: 'Users & roles', href: 'users.html' },
    // Directly under Users & roles: a code that signs somebody in without their SMS is
    // account administration, and it sits with the desk that already does that.
    { key: 'super-otp', label: 'Super OTP', href: 'super-otp.html' },
    // Directly under Super OTP, because it is the evidence that desk decides on: whether the
    // code ever reached the phone, and so whether the office was right to be asked for one.
    { key: 'otp-pipeline', label: 'OTP pipeline', href: 'otp-pipeline.html' },
    // Directly under Users & roles, because it is the other half of the same job. That screen
    // says which pages an account opens; this one says how much of the network it sees
    // through them — and an account that can edit zones can widen its own view.
    { key: 'zones', label: 'Zones', href: 'zones.html' },
    // Last, and directly under Users & roles: the trail records who read a farmer's
    // Aadhaar card and who took a workbook of bank details away, and the desk that
    // administers accounts is the one that answers for it.
    { key: 'logs', label: 'Audit log', href: 'logs.html' },
    // Directly under the Audit log, and the foot of the sidebar: taking a cold copy of the whole
    // database is the one entry here that is an action rather than a screen to read, and the
    // trail above it is where that action is recorded. `superAdminOnly` keeps it out of every
    // other account's sidebar — it is not a portal section an admin can be granted, it is the
    // keys to the building, and the endpoint behind it refuses anyone else regardless.
    { key: 'backup', label: 'Backup', href: 'backup.html', superAdminOnly: true },
  ];

  /* `className` is optional — a notice's glyph is sized by its container, not by a class. */
  function icon(key, className) {
    return (
      '<svg' +
      (className ? ' class="' + className + '"' : '') +
      ' viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="' +
      (ICONS[key] || '') +
      '" /></svg>'
    );
  }

  function escapeHtml(value) {
    return $('<div>')
      .text(value === null || value === undefined ? '' : String(value))
      .html();
  }

  /**
   * The sections this account has been given, in sidebar order.
   *
   * `null` means the answer is not known yet — the profile is cached at sign-in, but a tab
   * opened from a bookmark can reach a screen before it has been fetched. Drawing the whole
   * menu and correcting it a moment later is the lesser wrong: a sidebar that flashes empty
   * on every cold load reads as a broken portal, and nothing here decides access anyway —
   * the endpoints behind each section refuse what this account may not reach.
   */
  function assigned() {
    const stored = MaitAI.api.profile.get();
    return stored && stored.portal_sections ? stored.portal_sections : null;
  }

  function visibleSections() {
    const keys = assigned();
    return SECTIONS.filter(function (section) {
      // A Super-Admin-only entry (the backup) is never in `portal_sections` — it is not a
      // grantable section — so it would be filtered straight out below. It is decided by role
      // on its own, and shown to no one else even while the profile is still loading.
      if (section.superAdminOnly) {
        return isSuperAdmin();
      }
      // `null` means the profile has not loaded yet: draw the whole menu and correct it when it
      // arrives, the same bet renderSidebar documents. A `section` override lets a page ride an
      // existing grant (SUGAM under Reports) rather than need a portal section of its own.
      return !keys || keys.indexOf(section.section || section.key) >= 0;
    });
  }

  function isAssigned(key) {
    const section = SECTIONS.filter(function (s) {
      return s.key === key;
    })[0];
    // The backup page is reached by role, not by an assigned section — checking it against
    // `portal_sections` would refuse the Super Admin it is drawn for.
    if (section && section.superAdminOnly) {
      return isSuperAdmin();
    }
    const keys = assigned();
    // Honour a `section` override (SUGAM is reached through the Reports grant), falling back to
    // the page's own key for every ordinary section.
    const grant = (section && section.section) || key;
    return !keys || !key || keys.indexOf(grant) >= 0;
  }

  /**
   * Whether this account is a Super Admin.
   *
   * The Backup section is drawn for them alone, because taking a cold copy of the whole database
   * is not a portal *section* an admin can be given — it is the keys to the building, and the
   * endpoint behind the page refuses anyone else regardless. Hiding it here is the courtesy;
   * the server is the control.
   */
  function isSuperAdmin() {
    const stored = MaitAI.api.profile.get();
    return !!(stored && stored.role === 'super_admin');
  }

  function renderSidebar(active) {
    const links = visibleSections()
      .map(function (section) {
        const isActive = section.key === active;
        return [
          '<a class="side__link' + (isActive ? ' is-active' : '') + '"',
          ' href="' + section.href + '"' + (isActive ? ' aria-current="page"' : '') + '>',
          icon(section.key, 'side__icon'),
          '<span class="side__label">' + escapeHtml(section.label) + '</span>',
          section.badge ? '<span class="side__badge" id="exception-badge" hidden>0</span>' : '',
          '</a>',
        ].join('');
      })
      .join('');

    return [
      '<aside class="side">',
      // `.brand` is the shared wordmark (brand.css) — the same tile sign-in shows, so the
      // portal does not appear to change product the moment someone logs in.
      '<div class="brand side__mark">',
      '<span class="brand__name">MAIT AI</span>',
      '<span class="brand__sub">ADMIN PORTAL</span>',
      '</div>',
      '<nav aria-label="Main">' + links + '</nav>',
      '</aside>',
    ].join('');
  }

  /**
   * Fill the icon slots the shared components leave empty.
   *
   * A notice already carries its tone in its markup and a filter search box is the same box on
   * every screen, so the glyph is decided here rather than pasted into eleven HTML files —
   * the same reason the sidebar is not copied into them. Both are decorative and marked
   * `aria-hidden`: the notice's words and the field's own label carry the meaning.
   */
  function decorate() {
    $('.notice__icon').each(function () {
      const $slot = $(this);
      if ($slot.children().length) {
        return;
      }
      const $notice = $slot.closest('.notice');
      const tone = Object.keys(NOTICE_ICON).filter(function (cls) {
        return $notice.hasClass(cls);
      })[0];
      $slot.html(icon(NOTICE_ICON[tone] || 'info'));
    });

    $('.filters__search').each(function () {
      const $input = $(this);
      if ($input.parent().hasClass('search')) {
        return;
      }
      $input.wrap('<div class="search"></div>').before(icon('search', 'search__icon'));
    });

    // Selects and date fields are replaced outright — see controls.js. Styling the closed box
    // never reached the menu or the calendar that drops out of it, because the browser draws
    // those outside the page.
    if (MaitAI.controls) {
      MaitAI.controls.mount();
    }
  }

  /**
   * What a screen this account was not given looks like.
   *
   * Not a redirect. Somebody following a link from an email, or a bookmark left from before
   * their access was narrowed, has asked a specific question — bouncing them to the
   * dashboard answers a different one and leaves them to work out what happened. The
   * sidebar stays, so the sections they do have are one click away.
   */
  function refuse(active) {
    const $shell = $('.shell');
    if (!$shell.find('.side').length) {
      $shell.prepend(renderSidebar(null));
      wireAccount();
    }
    const asked = SECTIONS.filter(function (section) {
      return section.key === active;
    })[0];
    const first = visibleSections()[0];

    $('.content').html(
      [
        '<header class="topbar"><div>',
        '<h1 class="topbar__title">Not one of your sections</h1>',
        '<p class="topbar__meta">Portal access is set per account on Users &amp; roles</p>',
        '</div><div class="topbar__actions">',
        '<button class="btn btn--logout" id="account" type="button">Log out</button>',
        '</div></header>',

        '<div class="notice notice--warn">',
        '<span class="notice__icon" aria-hidden="true">',
        icon('warn'),
        '</span><div><p class="notice__title">',
        asked
          ? escapeHtml(asked.label) + ' has not been assigned to this account.'
          : 'This screen has not been assigned to this account.',
        '</p><p class="notice__body">',
        first
          ? 'Everything you have been given is still in the sidebar. If you need this one, ' +
            'ask an administrator to add it.'
          : 'No sections are assigned to this account yet, which is why the sidebar is ' +
            'empty. An administrator sets them on Users &amp; roles.',
        '</p></div></div>',

        first
          ? '<a class="btn btn--primary" href="' +
            first.href +
            '">Go to ' +
            escapeHtml(first.label) +
            '</a>'
          : '',
      ].join('')
    );
    wireAccount();
  }

  /**
   * Re-read who is signed in, after the page has already drawn itself from the cache.
   *
   * Access changes while people are logged in — that is the whole point of assigning it —
   * and the cached copy is from sign-in. Cheap enough to do on every page load, and the
   * screen only moves if the answer actually changed.
   */
  function refreshProfile(active) {
    const before = JSON.stringify(assigned());
    MaitAI.api.me().done(function () {
      // Always, and before the section comparison below returns early. The cached profile is
      // from sign-in and a tab opened from a bookmark has none at all, so this is the first
      // moment the screen can know it is scoped — without it the line appears only on the
      // second page somebody visits, which is worse than never appearing at all.
      MaitAI.shell.scopeNote();
      if (JSON.stringify(assigned()) === before) {
        return;
      }
      $('.side').replaceWith(renderSidebar(active));
      if (!isAssigned(active)) {
        refuse(active);
      }
    });
  }

  /**
   * Sign the user out and return to login.
   *
   * Clears the tokens whether or not the blacklist call succeeds — a refresh token this
   * browser can no longer reach is less dangerous than one left in session storage on a
   * shared back-office machine.
   */
  function wireAccount() {
    $(document).on('click', '#account', function () {
      MaitAI.api.logout().always(function () {
        window.location.href = 'login.html';
      });
    });
  }

  MaitAI.shell = {
    sections: SECTIONS,
    escapeHtml: escapeHtml,

    /**
     * One glyph from the portal's set, drawn in `currentColor`.
     *
     * Exposed for the slots a page can only fill once it knows what it is showing — the event
     * detail screen cannot put a tick on the Status tile in HTML, because the event might be
     * cancelled. Pages whose glyph is fixed still write the `<svg>` inline, the way the
     * dashboard's tiles do; there is no need for script to draw something that never changes.
     */
    icon: icon,

    /**
     * One query parameter, or ''.
     *
     * Exceptions and the dashboard link into the screens where a queue is actually worked, and
     * a link that lands on an unfiltered roster of 1,900 Maits has answered a different
     * question than the one that was clicked. The filter travels in the URL so the deep link
     * is also shareable and survives a refresh.
     */
    param: function (name) {
      return new URLSearchParams(window.location.search).get(name) || '';
    },

    /** Insert the sidebar, mark the current section, and fill the shared icon slots. */
    mount: function () {
      const $shell = $('.shell');
      const active = $shell.data('page');
      $shell.prepend(renderSidebar(active));
      wireAccount();
      decorate();
      MaitAI.shell.scopeNote();
      refreshProfile(active);
      return active;
    },

    /** Which sections this account may open — the access editor reads it. */
    assigned: assigned,

    /** Whether the signed-in account is a Super Admin — the Backup page gates its action on it. */
    isSuperAdmin: isSuperAdmin,

    /**
     * Where this account should land after signing in.
     *
     * The dashboard for most people, and the first section they actually hold for anyone
     * who was not given it. Sending a rates clerk to a screen that refuses them is a poor
     * first thing to see after typing a password.
     */
    landing: function () {
      const first = visibleSections()[0];
      return first ? first.href : 'index.html';
    },

    /** Re-run the icon slots after a screen has rendered notices of its own. */
    decorate: decorate,

    /**
     * Send anyone without a session to login, and anyone without this section elsewhere.
     *
     * Both for the same reason: the API would reject the requests anyway, and this is so a
     * back-office user sees a login form or a sentence explaining the refusal rather than a
     * screenful of empty tables and an error.
     *
     * Every screen already calls this before it loads anything, which is why the section
     * check lives here rather than in `mount` — a screen that has been refused must not go
     * on to fire the requests it was written to fire.
     *
     * The access list it checks is the profile cached at sign-in, and access is assigned while
     * people are logged in — that is the whole point of assigning it. So a refusal is verified
     * against the server before it stands: an operator an administrator has just given a section
     * (a zonal manager handed Stores, say) would otherwise be locked out of it until they signed
     * out and back in, because this returns before `mount` — the only other thing that refreshes
     * the profile — ever runs. If the fresh profile grants the page, it is loaded for real; only
     * a refusal the server confirms is left standing. Nothing is risked by checking, because the
     * endpoints behind the page refuse anything the account truly may not reach.
     */
    requireSession: function () {
      if (!MaitAI.api.tokens.get().access) {
        window.location.href = 'login.html';
        return false;
      }
      const active = $('.shell').data('page');
      if (isAssigned(active)) {
        return true;
      }
      refuse(active);
      MaitAI.api.me().done(function () {
        if (isAssigned(active)) {
          // Access confirmed since sign-in — load the page as if it had been allowed all along.
          window.location.reload();
        } else {
          // Still refused, now with a freshly drawn sidebar of what they do hold.
          refuse(active);
        }
      });
      return false;
    },

    /**
     * Say, under the page title, that these figures are not the whole network.
     *
     * Every screen a zone narrows draws this, and it is not decoration. A figure that has been
     * narrowed and does not admit it is worse than no figure at all: an area manager reads 412
     * inseminations, repeats it in a meeting as the network total, and nothing on the screen
     * ever said otherwise.
     *
     * **It installs its own slot.** Seventeen screens are scoped and none of them had a place
     * to put this; adding a `<span>` to seventeen HTML files is exactly the drift the shell
     * exists to prevent — sixteen would get it and the seventeenth would be the one somebody
     * reports. The topbar's meta line is on every screen by the same convention that puts a
     * sidebar on them, so the note is appended there.
     *
     * Nothing is drawn for an unscoped account, which is most of them. A line reading "all
     * zones" on every screen is a line people stop seeing, and then the one that matters is
     * invisible too.
     */
    scopeNote: function () {
      const stored = MaitAI.api.profile.get();
      const zones = (stored && stored.zones) || {};
      const scoped = zones.scoped && (zones.names || []).length;

      let $slot = $('#scope-note');
      if (!$slot.length) {
        if (!scoped) {
          // Nothing to say, so nothing is put in the document at all.
          return;
        }
        const $meta = $('.topbar__meta').first();
        if (!$meta.length) {
          return;
        }
        // A separator only when there is already something to be separated from — the
        // dashboard's meta line opens with the date, the zones screen's with a count, and a
        // screen whose line is otherwise empty must not start with a stray middot.
        if ($.trim($meta.text())) {
          $meta.append(' · ');
        }
        $slot = $('<span id="scope-note"></span>').appendTo($meta);
      }

      if (!scoped) {
        $slot.empty().prop('hidden', true);
        return;
      }
      $slot
        .prop('hidden', false)
        .html(
          '<span class="scope" title="Your account is limited to these zones">' +
            icon('zones', 'scope__icon') +
            '<span>' +
            escapeHtml(zones.names.join(', ')) +
            '</span></span>'
        );
    },

    /** Update the count of things needing a human, shown on every screen. */
    setExceptionCount: function (count) {
      const $badge = $('#exception-badge');
      if (!$badge.length) {
        return;
      }
      $badge.text(count).prop('hidden', !count);
    },

    /**
     * Show a page-level message without leaving the operator looking at a blank table.
     *
     * `good` exists so a finished import can say so in green. Reporting a clean result in the
     * same yellow used for a backlog teaches an operator to read yellow as "nothing to see".
     */
    alert: function (message, tone) {
      const glyph = tone === 'warn' ? 'warn' : tone === 'good' ? 'good' : 'bad';
      const cls = 'notice notice--' + (tone === 'warn' ? 'warn' : tone === 'good' ? 'good' : 'bad');
      $('#alert-region').html(
        '<div class="' +
          cls +
          '"><span class="notice__icon" aria-hidden="true">' +
          icon(glyph) +
          '</span>' +
          '<div><p class="notice__title">' +
          escapeHtml(message) +
          '</p></div></div>'
      );
    },

    clearAlert: function () {
      $('#alert-region').empty();
    },
  };
})(window.MaitAI, jQuery);
