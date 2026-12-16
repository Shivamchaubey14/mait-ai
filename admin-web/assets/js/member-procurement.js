/**
 * Member milk-procurement history.
 *
 * Opened from a member's page (or from the search box here) to read her pouring cycle by cycle.
 * A cycle is one of the dairy's three ten-day payment windows — the 1st–10th, the 11th–20th and
 * the 21st–end — and the server hands them back already grouped and de-duplicated from SAP's
 * overlapping cumulative snapshots, newest first, with the AI drawn against each cycle's milk.
 *
 * The current (open) cycle is the one the screen is read for: it is what backs a new
 * insemination, so its credit-left is the headline figure. The earlier cycles are settled — paid
 * out, their AI charges recovered — and kept for the record.
 *
 * Read-only. Search jumps to another member; the date range narrows which cycles are shown.
 */

(function (MaitAI, $) {
  'use strict';

  const ui = MaitAI.ui;
  const shell = MaitAI.shell;

  const state = { code: null, cycles: [], loadSeq: 0 };

  /* --- the cycle table ---------------------------------------------------------------------- */

  /** A rupee figure, or a muted dash when there is nothing to show rather than a bare ₹0. */
  function moneyOrDash(value) {
    const n = Number(value);
    return value === null || value === undefined || isNaN(n) || n === 0 ? '—' : ui.money(n);
  }

  /** The carry-forward balance cell — a muted dash at zero, or the owed figure in the warn key. */
  function balanceCell(value) {
    const n = Number(value);
    if (value === null || value === undefined || isNaN(n) || n <= 0) {
      return '—';
    }
    return '<span class="cycle-row__owing">' + ui.money(n) + '</span>';
  }

  function cycleRow(cycle) {
    const open = cycle.status === 'open';
    const recovered = open ? cycle.ai_taken : cycle.deduction;
    const leftOrPaid = open ? cycle.available : cycle.net_value;

    return (
      '<tr class="' +
      (cycle.is_current ? 'cycle-row--current' : '') +
      '">' +
      '<td>' +
      ui.escapeHtml(ui.date(cycle.from_date) + ' – ' + ui.date(cycle.to_date)) +
      (cycle.is_current ? ' ' + ui.pill('Current', 'info') : '') +
      (cycle.pouring_days
        ? '<span class="cycle-row__days">' +
          ui.escapeHtml(
            cycle.pouring_days + (cycle.pouring_days === 1 ? ' pouring day' : ' pouring days')
          ) +
          '</span>'
        : '') +
      '</td>' +
      '<td class="table__num">' +
      ui.number(Number(cycle.qty)) +
      '</td>' +
      '<td class="table__num">' +
      ui.money(Number(cycle.amount)) +
      '</td>' +
      '<td class="table__num">' +
      moneyOrDash(cycle.share) +
      '</td>' +
      '<td class="table__num">' +
      moneyOrDash(recovered) +
      '</td>' +
      '<td class="table__num">' +
      (leftOrPaid === null || leftOrPaid === undefined ? '—' : ui.money(Number(leftOrPaid))) +
      '</td>' +
      '<td class="table__num">' +
      balanceCell(cycle.balance) +
      '</td>' +
      '<td>' +
      ui.pill(open ? 'Open' : 'Settled', open ? 'info' : 'good') +
      '</td>' +
      '</tr>'
    );
  }

  /** A cycle is shown when its window overlaps the chosen date range (either end optional). */
  function withinRange(cycle, from, to) {
    if (from && cycle.to_date < from) {
      return false;
    }
    if (to && cycle.from_date > to) {
      return false;
    }
    return true;
  }

  function visibleCycles() {
    const from = $('#filter-from').val();
    const to = $('#filter-to').val();
    const openOnly = $('#filter-open').attr('aria-pressed') === 'true';
    return state.cycles.filter(function (cycle) {
      if (openOnly && cycle.status !== 'open') {
        return false;
      }
      return withinRange(cycle, from, to);
    });
  }

  function renderTable() {
    const rows = visibleCycles();
    const total = state.cycles.length;
    $('#cycles-count').text(
      total
        ? rows.length === total
          ? total + (total === 1 ? ' cycle' : ' cycles')
          : rows.length + ' of ' + total + ' cycles'
        : ''
    );
    ui.rows(
      $('#cycle-rows'),
      rows,
      cycleRow,
      total ? 'No cycles in that date range.' : 'No milk procurement on record yet.',
      8
    );
  }

  function renderTiles() {
    const current = state.cycles.filter(function (c) {
      return c.is_current;
    })[0];

    if (current && current.status === 'open') {
      $('#current-available').text(ui.money(Number(current.available)));
      $('#current-qty').text(ui.number(Number(current.qty)) + ' L');
      $('#current-ai').text(moneyOrDash(current.ai_taken));
      $('#current-foot').text(
        ui.date(current.from_date) +
          ' – ' +
          ui.date(current.to_date) +
          ' · milk left to recover from'
      );
      $('#current-tile').removeClass('tile--info').addClass('tile--good');
    } else {
      // No open cycle — the latest is settled, or she has none. There is no running credit.
      $('#current-available').text('—');
      $('#current-qty').text(current ? ui.number(Number(current.qty)) + ' L' : '—');
      $('#current-ai').text(current ? moneyOrDash(current.ai_taken) : '—');
      $('#current-foot').text(
        state.cycles.length ? 'The latest cycle is settled — no open credit' : 'No milk on record'
      );
      $('#current-tile').removeClass('tile--good').addClass('tile--info');
    }

    // The share taken this cycle, and the running carry-forward balance — read off the current
    // cycle, or the latest on record when none is open. The balance tile warms to the warn key
    // when she is carrying an unrecovered AI, so an outstanding debt is seen at a glance.
    const head = current || state.cycles[0];
    $('#current-share').text(head ? moneyOrDash(head.share) : '—');

    const balance = head ? Number(head.balance) : 0;
    const owing = balance > 0;
    $('#current-balance')
      .text(owing ? ui.money(balance) : '—')
      .toggleClass('tile__value--warn', owing);
    $('#balance-tile').toggleClass('tile--warn', owing).toggleClass('tile--info', !owing);
    $('#balance-foot').text(
      owing ? 'Unrecovered AI carried forward — still owed' : 'Nothing carried forward'
    );

    $('#cycle-count').text(ui.number(state.cycles.length));
  }

  /* --- loading one member ------------------------------------------------------------------- */

  function load(code) {
    const seq = ++state.loadSeq;
    state.code = code;
    $('#cycle-rows').attr('aria-busy', 'true');

    MaitAI.api
      .memberProcurement(code)
      .done(function (data) {
        if (seq !== state.loadSeq) {
          return; // a newer search landed first
        }
        state.cycles = data.cycles || [];
        document.title = (data.member_name || 'Milk procurement') + ' · Mait AI Admin';
        $('#member-name').text(data.member_name || 'Milk procurement');
        $('#member-meta').text(
          (data.member_code || '') +
            (data.mpp_name ? ' · ' + data.mpp_name : '') +
            (data.mpp_code ? ' (' + data.mpp_code + ')' : '')
        );
        $('#back').attr('href', 'member.html?code=' + encodeURIComponent(code));
        $('#back-label').text('The member');
        shell.clearAlert();
        renderTiles();
        renderTable();
      })
      .fail(function (problem) {
        if (seq !== state.loadSeq) {
          return;
        }
        shell.alert(
          problem.status === 404
            ? 'That member does not exist, or is outside your zones.'
            : problem.detail
        );
        state.cycles = [];
        renderTiles();
        renderTable();
      });
  }

  /* --- the member search -------------------------------------------------------------------- */

  let searchTimer = null;

  function optionRow(member) {
    const sub = [member.member_code, member.mpp_name].filter(Boolean).join(' · ');
    return (
      '<button class="psearch__option" type="button" role="option" data-code="' +
      ui.escapeHtml(member.member_code) +
      '">' +
      '<span class="psearch__option-name">' +
      ui.escapeHtml(member.member_name || 'Member') +
      '</span>' +
      '<span class="psearch__option-sub">' +
      ui.escapeHtml(sub) +
      '</span>' +
      '</button>'
    );
  }

  function showResults(html) {
    $('#psearch-results').html(html).prop('hidden', false);
    $('#member-search').attr('aria-expanded', 'true');
  }

  function hideResults() {
    $('#psearch-results').prop('hidden', true).empty();
    $('#member-search').attr('aria-expanded', 'false');
  }

  function runSearch(term) {
    MaitAI.api
      .members({ search: term, limit: 8 })
      .done(function (page) {
        const results = (page.results || []).slice(0, 8);
        if (!results.length) {
          showResults('<p class="psearch__empty">No member matches that.</p>');
          return;
        }
        showResults(results.map(optionRow).join(''));
      })
      .fail(function () {
        hideResults();
      });
  }

  function wireSearch() {
    $('#member-search').on('input', function () {
      const term = $(this).val().trim();
      window.clearTimeout(searchTimer);
      if (term.length < 2) {
        hideResults();
        return;
      }
      searchTimer = window.setTimeout(function () {
        runSearch(term);
      }, 250);
    });

    // Choosing a member loads her history in place and writes the code into the URL, so the page
    // can be refreshed or shared on exactly what is being read.
    $('#psearch-results').on('click', '.psearch__option', function () {
      const code = $(this).data('code');
      $('#member-search').val('');
      hideResults();
      if (window.history && window.history.replaceState) {
        window.history.replaceState(
          null,
          '',
          'member-procurement.html?code=' + encodeURIComponent(code)
        );
      }
      load(String(code));
    });

    // A click outside the box, or Escape, puts the dropdown away — what a menu is expected to do.
    $(document).on('mousedown', function (event) {
      if (!$(event.target).closest('#psearch').length) {
        hideResults();
      }
    });
    $('#member-search').on('keydown', function (event) {
      if (event.key === 'Escape') {
        hideResults();
      }
    });
  }

  /* --- boot --------------------------------------------------------------------------------- */

  $(function () {
    if (!shell.requireSession()) {
      return;
    }
    shell.mount();
    wireSearch();

    // The date range and the open-only chip narrow what is already loaded — no re-fetch.
    $('#filter-from, #filter-to').on('change', renderTable);
    $('#filter-open').on('click', function () {
      const on = $(this).attr('aria-pressed') === 'true';
      $(this).attr('aria-pressed', String(!on));
      renderTable();
    });

    const code = shell.param('code');
    if (!code) {
      // Reached without a member — a bookmark to the bare page. The search box is the way in, so
      // say so rather than showing a screen of dashes.
      $('#member-name').text('Milk procurement');
      $('#member-meta').text('Search a member above to read her pouring cycles.');
      $('#back').attr('href', 'members.html');
      $('#back-label').text('All members');
      ui.rows($('#cycle-rows'), [], cycleRow, 'Search a member to see her cycles.', 8);
      return;
    }
    load(code);
  });
})(window.MaitAI, jQuery);
