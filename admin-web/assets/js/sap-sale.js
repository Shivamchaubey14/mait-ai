/**
 * SAP Sale Generator.
 *
 * The SUGAM demand + the member (vendor) master become the SAP sales-order upload files
 * (Cattle Feed / Ghee / AI) in a ZIP. Ported from the shwetDhara project. Nothing is persisted;
 * the ZIP is held in memory for the Download button and a summary is rendered below.
 */
(function (MaitAI, $) {
  'use strict';

  const ui = MaitAI.ui;

  const files = { demand_files: null, member_file: null, material_file: null };
  let lastBlob = null;
  let lastName = 'SAP_Orders.zip';
  // True once we know the SAP-upload page has a member master on record to reuse. Then the
  // member card is already satisfied and only a *different* file need be uploaded.
  let memberOnRecord = false;

  /** Demand + a member master (uploaded here OR already on record) + the order date. */
  function ready() {
    return !!(
      files.demand_files &&
      (files.member_file || memberOnRecord) &&
      $('#order-date').val()
    );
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
    $('#generate').prop('disabled', !ready());
  }

  function busy(on) {
    $('#progress').prop('hidden', !on);
    $('#generate').prop('disabled', on || !ready());
  }

  function tiles(s) {
    const items = [
      { value: ui.number(s.written || 0), label: 'Rows written', cls: 'tile--good' },
      { value: ui.number((s.files || []).length), label: 'Files', cls: '' },
      { value: ui.number(s.total_lines || 0), label: 'Demand lines', cls: '' },
      { value: ui.number(s.skipped_status || 0), label: 'Skipped (not Approved)', cls: '' },
      {
        value: ui.number((s.unmapped_total || 0) + (s.unknown_total || 0)),
        label: 'Needs a look',
        cls: s.unmapped_total || s.unknown_total ? 'tile--warn' : '',
      },
    ];
    return (
      '<div class="sap__tiles">' +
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

  function filesTable(s) {
    const rows = (s.files || [])
      .map(function (f) {
        return (
          '<tr><td>' +
          ui.escapeHtml(f.filename) +
          '</td><td class="table__num">' +
          ui.number(f.rows || 0) +
          '</td></tr>'
        );
      })
      .join('');
    return (
      '<section class="panel panel--flush"><div class="panel__head panel__head--flush">' +
      '<h2 class="panel__title">Files in the ZIP</h2></div>' +
      '<div class="table-wrap"><table class="table"><thead><tr>' +
      '<th scope="col">File</th><th class="table__num" scope="col">Rows</th>' +
      '</tr></thead><tbody>' +
      (rows || '<tr><td colspan="2"><span class="table__sub">No files</span></td></tr>') +
      '</tbody></table></div></section>'
    );
  }

  function notes(s) {
    const bits = [];
    if (s.unmapped_total) {
      const names = (s.unmapped_products || [])
        .map(function (p) {
          return ui.escapeHtml(p.name || p.code) + ' (' + p.count + ')';
        })
        .join(', ');
      bits.push(
        '<strong>' +
          s.unmapped_total +
          ' product(s) have no SAP mapping</strong> and were left out: ' +
          names +
          '. Add them to the material mapping to include them.'
      );
    }
    if (s.unknown_total) {
      const codes = (s.unknown_members || [])
        .map(function (m) {
          return ui.escapeHtml(m.member_code) + ' (' + m.count + ')';
        })
        .join(', ');
      bits.push(
        '<strong>' +
          s.unknown_total +
          ' member(s) were not in the master</strong> and were left out: ' +
          codes +
          '.'
      );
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
    const html =
      '<div class="sap__resultHead">' +
      '<h2 class="sap__resultTitle">SAP sales orders</h2>' +
      '<button class="btn btn--dark" id="download" type="button">' +
      '<svg class="btn__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M12 4v12m0 0-5-5m5 5 5-5M4 20h16" /></svg> Download ZIP</button>' +
      '</div>' +
      tiles(summary) +
      notes(summary) +
      filesTable(summary);
    $('#results').html(html);
  }

  function generate() {
    if (!ready()) {
      return;
    }
    MaitAI.shell.clearAlert();
    busy(true);

    const form = new FormData();
    for (let i = 0; i < files.demand_files.length; i += 1) {
      form.append('demand_files', files.demand_files[i]);
    }
    // Only send a member master if one was uploaded here; otherwise the server reuses the latest
    // from the SAP upload page.
    if (files.member_file) {
      form.append('member_file', files.member_file[0]);
    }
    if (files.material_file) {
      form.append('material_file', files.material_file[0]);
    }
    form.append('order_date', $('#order-date').val());
    form.append('approved_only', $('#approved-only').is(':checked') ? '1' : '0');

    MaitAI.api
      .generateSapOrder(form)
      .then(function (result) {
        busy(false);
        lastBlob = result.blob;
        lastName = result.filename || lastName;
        if (!result.summary) {
          MaitAI.shell.alert('The files were built, but the summary could not be read.', 'warn');
          return;
        }
        render(result.summary);
      })
      .catch(function (problem) {
        busy(false);
        // A no-rows result comes back as a 400 with the summary attached; show the reason.
        MaitAI.shell.alert((problem && problem.detail) || 'Could not generate the SAP files.');
      });
  }

  function saveZip() {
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

  /** Show the member master already on record (from SAP upload), so it need not be re-uploaded. */
  function loadMemberInfo() {
    MaitAI.api
      .sapMemberMaster()
      .done(function (info) {
        if (!info || !info.available) {
          // None on record — the card is a required upload. Say so on the meta line.
          if (!files.member_file) {
            $('.drop[data-field="member_file"] [data-file]').text(
              'None on record — choose a member master'
            );
          }
          return;
        }
        memberOnRecord = true;
        const $card = $('.drop[data-field="member_file"]');
        let label = 'Using latest: ' + (info.file_name || 'member master');
        if (info.uploaded_at) {
          const d = new Date(info.uploaded_at);
          if (!isNaN(d.getTime())) {
            label += ' · ' + d.toLocaleDateString();
          }
        }
        // Only reflect the on-record file if the operator has not chosen their own.
        if (!files.member_file) {
          $card.addClass('is-set').find('[data-file]').text(label);
        }
        $('#generate').prop('disabled', !ready());
      })
      .fail(function () {
        /* leave the card as a plain upload */
      });
  }

  $(function () {
    if (!MaitAI.shell.requireSession()) {
      return;
    }
    MaitAI.shell.mount();
    loadMemberInfo();

    $('[data-upload]').on('change', function () {
      setChosen($(this).data('upload'), this.files);
    });
    $('#order-date').on('change', function () {
      $('#generate').prop('disabled', !ready());
    });
    $('#generate').on('click', generate);
    $('#results').on('click', '#download', saveZip);
  });
})(window.MaitAI, window.jQuery);
