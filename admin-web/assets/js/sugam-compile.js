/**
 * SUGAM Compiler (W — SUGAM demand vs milk money).
 *
 * Three sheets go up — the product rate master, the member money sheet (SAP procurement report)
 * and the SUGAM demand — and one compiled workbook comes back, with a summary the page renders:
 * how many members are within their milk money, how many are over, and for each over-budget
 * member the products to remove so the bill settles. Nothing is persisted; the workbook is held
 * in memory for the Download button.
 */
(function (MaitAI, $) {
  'use strict';

  const ui = MaitAI.ui;

  // The three slots. demand allows many files; the other two are single.
  const files = { rate_file: null, money_file: null, demand_files: null };

  // The compiled workbook from the last run, kept so Download saves it without a second upload.
  let lastBlob = null;
  let lastName = 'SUGAM_Compiled.xlsx';

  /** '₹1,234.5' — whole rupees mostly, up to two decimals, Indian grouping. */
  function rupees(value) {
    if (value === null || value === undefined || value === '') {
      return '—';
    }
    return '₹' + Number(value).toLocaleString('en-IN', { maximumFractionDigits: 2 });
  }

  function allChosen() {
    return !!(files.rate_file && files.money_file && files.demand_files);
  }

  function setChosen(field, fileList) {
    files[field] = fileList && fileList.length ? fileList : null;
    const $card = $('.drop[data-field="' + field + '"]');
    const $meta = $card.find('[data-file]');
    if (!files[field]) {
      $card.removeClass('is-set');
    } else {
      $card.addClass('is-set');
      $meta.text(
        files[field].length > 1 ? files[field].length + ' files chosen' : files[field][0].name
      );
    }
    $('#compile').prop('disabled', !allChosen());
  }

  function busy(on) {
    $('#progress').prop('hidden', !on);
    $('#compile').prop('disabled', on || !allChosen());
  }

  /** The summary tiles across the top of the result. */
  function tiles(s) {
    const items = [
      { value: ui.number(s.members || 0), label: 'Members', cls: '' },
      { value: ui.number(s.within_budget || 0), label: 'Within budget', cls: 'tile--within' },
      { value: ui.number(s.over_budget || 0), label: 'Over budget', cls: 'tile--over' },
      { value: ui.number(s.no_milk_on_record || 0), label: 'No milk on record', cls: '' },
      { value: rupees(s.total_deficit || 0), label: 'Total deficit', cls: '' },
    ];
    return (
      '<div class="sugam__tiles">' +
      items
        .map(function (t) {
          return (
            '<div class="tile ' +
            t.cls +
            '"><div class="tile__value">' +
            ui.escapeHtml(String(t.value)) +
            '</div><div class="tile__label">' +
            ui.escapeHtml(t.label) +
            '</div></div>'
          );
        })
        .join('') +
      '</div>'
    );
  }

  /** One row per over-budget member: what they demanded, their money, and what to remove. */
  function actionRow(a) {
    const chips = (a.remove || [])
      .map(function (r) {
        return (
          '<span class="chip">' + ui.escapeHtml(r.product) + ' · ' + rupees(r.value) + '</span>'
        );
      })
      .join('');
    // "No milk on record" members have their whole demand removed (nothing to deduct from);
    // flag the reason so they read differently from the over-budget rows.
    const noMilk = /no milk/i.test(a.reason || '');
    const reasonPill = a.reason
      ? ' ' + ui.pill(noMilk ? 'No milk' : 'Over budget', noMilk ? 'bad' : 'warn')
      : '';
    return (
      '<tr>' +
      '<td>' +
      ui.escapeHtml(a.member_name || '—') +
      reasonPill +
      '<span class="table__sub">' +
      ui.escapeHtml(a.member_code || '') +
      (a.mpp_name ? ' · ' + ui.escapeHtml(a.mpp_name) : '') +
      '</span></td>' +
      '<td><span class="table__code">' +
      ui.escapeHtml(a.vendor_code || '—') +
      '</span></td>' +
      '<td class="table__num sugam__money">' +
      rupees(a.total_value) +
      '</td>' +
      '<td class="table__num sugam__money">' +
      rupees(a.available) +
      '</td>' +
      '<td class="table__num sugam__money sugam__deficit">' +
      rupees(a.deficit) +
      '</td>' +
      '<td><div class="sugam__removals">' +
      (chips || '<span class="table__sub">—</span>') +
      '</div></td>' +
      '<td class="table__num sugam__money">' +
      rupees(a.settled) +
      '</td>' +
      '</tr>'
    );
  }

  /** A plain note card (unmatched products / skipped lines), only when there is something. */
  function notes(s) {
    const bits = [];
    if (s.unmatched_total) {
      const names = (s.unmatched_products || [])
        .map(function (p) {
          return ui.escapeHtml(p.name || p.code) + ' (' + p.count + ')';
        })
        .join(', ');
      bits.push(
        '<strong>' +
          s.unmatched_total +
          ' product(s) had no rate</strong> and were not valued: ' +
          names +
          '.'
      );
    }
    if (s.skipped_status) {
      bits.push(s.skipped_status + ' line(s) skipped (not Approved).');
    }
    if (s.bad_qty) {
      bits.push(s.bad_qty + ' line(s) skipped (no quantity).');
    }
    if (!bits.length) {
      return '';
    }
    return (
      '<div class="notice"><span class="notice__icon" aria-hidden="true"></span><div>' +
      '<p class="notice__title">Worth a look</p><p class="notice__body">' +
      bits.join(' ') +
      '</p></div></div>'
    );
  }

  function render(summary) {
    const over = summary.action_needed || [];
    let table;
    if (over.length) {
      table =
        '<div class="table-wrap"><table class="table"><thead><tr>' +
        '<th scope="col">Member</th>' +
        '<th scope="col">Vendor code</th>' +
        '<th class="table__num" scope="col">Demanded</th>' +
        '<th class="table__num" scope="col">Milk money</th>' +
        '<th class="table__num" scope="col">Deficit</th>' +
        '<th scope="col">Remove these products</th>' +
        '<th class="table__num" scope="col">Settles at</th>' +
        '</tr></thead><tbody>' +
        over.map(actionRow).join('') +
        '</tbody></table></div>';
    } else {
      table =
        '<div class="notice"><span class="notice__icon" aria-hidden="true"></span><div>' +
        '<p class="notice__title">Everyone is within budget</p>' +
        '<p class="notice__body">No member demanded more than their milk can cover.</p>' +
        '</div></div>';
    }

    const html =
      '<div class="sugam__resultHead">' +
      '<h2 class="sugam__resultTitle">Compiled demand</h2>' +
      '<button class="btn btn--dark" id="download" type="button">' +
      '<svg class="btn__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M12 4v12m0 0-5-5m5 5 5-5M4 20h16" /></svg> Download workbook</button>' +
      '</div>' +
      tiles(summary) +
      notes(summary) +
      '<section class="panel panel--flush"><div class="panel__head panel__head--flush">' +
      '<h2 class="panel__title">Action needed — members over their milk money</h2></div>' +
      table +
      '</section>';

    $('#results').html(html);
  }

  function compile() {
    if (!allChosen()) {
      return;
    }
    MaitAI.shell.clearAlert();
    busy(true);

    const form = new FormData();
    form.append('rate_file', files.rate_file[0]);
    form.append('money_file', files.money_file[0]);
    for (let i = 0; i < files.demand_files.length; i += 1) {
      form.append('demand_files', files.demand_files[i]);
    }
    form.append('approved_only', $('#approved-only').is(':checked') ? '1' : '0');

    MaitAI.api
      .compileSugam(form)
      .then(function (result) {
        busy(false);
        lastBlob = result.blob;
        lastName = result.filename || lastName;
        if (!result.summary) {
          MaitAI.shell.alert('The file was compiled, but the summary could not be read.', 'warn');
          return;
        }
        render(result.summary);
      })
      .catch(function (problem) {
        busy(false);
        MaitAI.shell.alert((problem && problem.detail) || 'Could not compile the demand.');
      });
  }

  function saveWorkbook() {
    if (!lastBlob) {
      return;
    }
    const link = document.createElement('a');
    link.href = URL.createObjectURL(lastBlob);
    link.download = lastName;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(link.href);
  }

  $(function () {
    if (!MaitAI.shell.requireSession()) {
      return;
    }
    MaitAI.shell.mount();

    $('[data-upload]').on('change', function () {
      setChosen($(this).data('upload'), this.files);
    });

    $('#compile').on('click', compile);

    // The Download button is written into the result each render, so it is bound by delegation.
    $('#results').on('click', '#download', saveWorkbook);
  });
})(window.MaitAI, window.jQuery);
