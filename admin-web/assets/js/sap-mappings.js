/**
 * SAP Mappings — the product → SAP-material links (and the three category files) the SAP Sale
 * Generator reads. Seeded with the dairy's known links; one (the Ghee pack) is flagged to
 * confirm. This screen lets the office see every mapping and edit, add or retire any of them.
 */
(function (MaitAI, $) {
  'use strict';

  const ui = MaitAI.ui;

  const CATEGORY_LABEL = { CATTLE_FEED: 'Cattle Feed', GHEE: 'Ghee', AI: 'AI Service' };

  const state = { categories: [], mappings: [], term: '' };

  /** A DRF response is either a plain array or a paginated `{ results: [...] }`. */
  function listOf(data) {
    return (data && (data.results || data)) || [];
  }

  /** A useful sentence from a DRF error: its field messages, else the generic detail. */
  function errorText(problem) {
    if (!problem) {
      return 'Something went wrong.';
    }
    const skip = { type: 1, title: 1, status: 1, detail: 1, errors: 1 };
    const lines = [];
    Object.keys(problem).forEach(function (key) {
      if (skip[key]) {
        return;
      }
      const val = problem[key];
      (Array.isArray(val) ? val : [val]).forEach(function (m) {
        if (m) {
          lines.push(String(m));
        }
      });
    });
    return lines.length ? lines.join(' ') : problem.detail || 'Something went wrong.';
  }

  /** VERIFY-flagged mappings (the seeded Ghee pack) wear a warning so they are not forgotten. */
  function isFlagged(mapping) {
    return /verify/i.test(mapping.notes || '');
  }

  /* --- categories ------------------------------------------------------------------------ */
  function categoryRow(c) {
    return (
      '<tr>' +
      '<td>' +
      ui.escapeHtml(c.category_display || CATEGORY_LABEL[c.category] || c.category) +
      '</td>' +
      '<td><span class="table__code">' +
      ui.escapeHtml(c.order_type || '—') +
      '</span></td>' +
      '<td>' +
      ui.escapeHtml(c.vkorg || '—') +
      '</td>' +
      '<td>' +
      ui.escapeHtml(c.vtweg || '—') +
      '</td>' +
      '<td>' +
      ui.escapeHtml(c.spart || '—') +
      '</td>' +
      '<td>' +
      ui.escapeHtml(c.sheet_name || '—') +
      '</td>' +
      '<td>' +
      ui.escapeHtml(c.filename || '—') +
      '</td>' +
      '<td class="table__num">' +
      (c.columns ? c.columns.length : 0) +
      '</td>' +
      '<td><button class="btn btn--soft" type="button" data-edit-category="' +
      c.id +
      '">Edit</button></td>' +
      '</tr>'
    );
  }

  function renderCategories() {
    ui.rows($('#category-rows'), state.categories, categoryRow, 'No categories configured.', 9);
  }

  /* --- mappings -------------------------------------------------------------------------- */
  function visibleMappings() {
    const term = state.term.trim().toLowerCase();
    if (!term) {
      return state.mappings;
    }
    return state.mappings.filter(function (m) {
      return (
        (m.indent_product_name || '').toLowerCase().indexOf(term) >= 0 ||
        (m.indent_product_code || '').toLowerCase().indexOf(term) >= 0 ||
        (m.sap_material_code || '').toLowerCase().indexOf(term) >= 0 ||
        (m.sap_material_desc || '').toLowerCase().indexOf(term) >= 0
      );
    });
  }

  function mappingRow(m) {
    const flagged = isFlagged(m);
    const status = m.is_active ? ui.pill('Active', 'good') : ui.pill('Off', null);
    const flag = flagged ? ' ' + ui.pill('Verify', 'warn') : '';
    const note = m.notes ? '<span class="table__sub">' + ui.escapeHtml(m.notes) + '</span>' : '';
    return (
      '<tr' +
      (flagged ? ' class="is-waiting"' : '') +
      '>' +
      '<td>' +
      ui.escapeHtml(m.indent_product_name) +
      note +
      '</td>' +
      '<td><span class="table__code">' +
      ui.escapeHtml(m.indent_product_code || '—') +
      '</span></td>' +
      '<td>' +
      ui.escapeHtml(CATEGORY_LABEL[m.category] || m.category) +
      '</td>' +
      '<td><span class="table__code">' +
      ui.escapeHtml(m.sap_material_code) +
      '</span></td>' +
      '<td>' +
      ui.escapeHtml(m.sap_material_desc || '—') +
      '</td>' +
      '<td>' +
      status +
      flag +
      '</td>' +
      '<td class="sap-actions">' +
      '<button class="btn btn--soft" type="button" data-edit="' +
      m.id +
      '">Edit</button> ' +
      '<button class="btn" type="button" data-delete="' +
      m.id +
      '">Delete</button>' +
      '</td>' +
      '</tr>'
    );
  }

  function renderMappings() {
    ui.rows($('#mapping-rows'), visibleMappings(), mappingRow, 'No mappings match that search.', 7);
  }

  /* --- mapping editor -------------------------------------------------------------------- */
  function openMapping(m) {
    $('#mapping-dialog-title').text(m ? 'Edit mapping' : 'Add mapping');
    $('#m-id').val(m ? m.id : '');
    $('#m-name').val(m ? m.indent_product_name : '');
    $('#m-code').val(m ? m.indent_product_code : '');
    $('#m-category').val(m ? m.category : 'CATTLE_FEED');
    $('#m-material').val(m ? m.sap_material_code : '');
    $('#m-desc').val(m ? m.sap_material_desc : '');
    $('#m-notes').val(m ? m.notes : '');
    $('#m-active').prop('checked', m ? !!m.is_active : true);
    document.getElementById('mapping-dialog').showModal();
  }

  function saveMapping(event) {
    event.preventDefault();
    const id = $('#m-id').val();
    const body = {
      indent_product_name: $('#m-name').val().trim(),
      indent_product_code: $('#m-code').val().trim(),
      category: $('#m-category').val(),
      sap_material_code: $('#m-material').val().trim(),
      sap_material_desc: $('#m-desc').val().trim(),
      notes: $('#m-notes').val().trim(),
      is_active: $('#m-active').is(':checked'),
    };
    const req = id ? MaitAI.api.updateSapMapping(id, body) : MaitAI.api.createSapMapping(body);
    req
      .done(function () {
        document.getElementById('mapping-dialog').close();
        MaitAI.shell.alert(id ? 'Mapping updated.' : 'Mapping added.', 'good');
        load();
      })
      .fail(function (problem) {
        MaitAI.shell.alert(errorText(problem));
      });
  }

  function deleteMapping(id) {
    const m = state.mappings.filter(function (x) {
      return String(x.id) === String(id);
    })[0];
    if (!m || !window.confirm('Delete the mapping for "' + m.indent_product_name + '"?')) {
      return;
    }
    MaitAI.api
      .deleteSapMapping(id)
      .done(function () {
        MaitAI.shell.alert('Mapping deleted.', 'good');
        load();
      })
      .fail(function (problem) {
        MaitAI.shell.alert(errorText(problem));
      });
  }

  /* --- category editor ------------------------------------------------------------------- */
  function openCategory(c) {
    $('#category-dialog-title').text('Edit ' + (c.category_display || c.category));
    $('#c-id').val(c.id);
    $('#c-order-type').val(c.order_type);
    $('#c-spart').val(c.spart);
    $('#c-vkorg').val(c.vkorg);
    $('#c-vtweg').val(c.vtweg);
    $('#c-sheet').val(c.sheet_name);
    $('#c-filename').val(c.filename);
    $('#c-columns').val(c.material_columns);
    document.getElementById('category-dialog').showModal();
  }

  function saveCategory(event) {
    event.preventDefault();
    const id = $('#c-id').val();
    const body = {
      order_type: $('#c-order-type').val().trim(),
      spart: $('#c-spart').val().trim(),
      vkorg: $('#c-vkorg').val().trim(),
      vtweg: $('#c-vtweg').val().trim(),
      sheet_name: $('#c-sheet').val().trim(),
      filename: $('#c-filename').val().trim(),
      material_columns: $('#c-columns').val().trim(),
    };
    MaitAI.api
      .updateSapCategory(id, body)
      .done(function () {
        document.getElementById('category-dialog').close();
        MaitAI.shell.alert('Category updated.', 'good');
        load();
      })
      .fail(function (problem) {
        MaitAI.shell.alert(errorText(problem));
      });
  }

  /* --- load ------------------------------------------------------------------------------ */
  function load() {
    MaitAI.shell.clearAlert();
    MaitAI.api
      .sapCategories()
      .done(function (data) {
        state.categories = listOf(data);
        renderCategories();
      })
      .fail(function () {
        ui.rows($('#category-rows'), [], categoryRow, 'Could not load categories.', 9);
      });
    MaitAI.api
      .sapMappings()
      .done(function (data) {
        state.mappings = listOf(data);
        renderMappings();
      })
      .fail(function () {
        ui.rows($('#mapping-rows'), [], mappingRow, 'Could not load mappings.', 7);
      });
  }

  $(function () {
    if (!MaitAI.shell.requireSession()) {
      return;
    }
    MaitAI.shell.mount();
    load();

    $('#add').on('click', function () {
      openMapping(null);
    });
    $('#mapping-form').on('submit', saveMapping);
    $('#mapping-cancel').on('click', function () {
      document.getElementById('mapping-dialog').close();
    });
    $('#category-form').on('submit', saveCategory);
    $('#category-cancel').on('click', function () {
      document.getElementById('category-dialog').close();
    });

    let debounce = null;
    $('#search').on('input', function () {
      state.term = this.value;
      window.clearTimeout(debounce);
      debounce = window.setTimeout(renderMappings, 200);
    });

    $('#mapping-rows').on('click', '[data-edit]', function () {
      const id = $(this).data('edit');
      openMapping(
        state.mappings.filter(function (m) {
          return String(m.id) === String(id);
        })[0]
      );
    });
    $('#mapping-rows').on('click', '[data-delete]', function () {
      deleteMapping($(this).data('delete'));
    });
    $('#category-rows').on('click', '[data-edit-category]', function () {
      const id = $(this).data('edit-category');
      openCategory(
        state.categories.filter(function (c) {
          return String(c.id) === String(id);
        })[0]
      );
    });
  });
})(window.MaitAI, window.jQuery);
