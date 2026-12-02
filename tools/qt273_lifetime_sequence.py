"""Measure surviving windows across the recorded pre-failure test sequence."""
import json
import os
import sys
import unittest
from collections import Counter

from PySide6 import __version__
from PySide6.QtCore import qVersion

from tests.qt_app import get_app
from tools.ci_shards import ROOT, WEIGHTS, iter_tests, make_plan
from tools.qt273_lifecycle import snapshot

TARGET = "tests.test_ui_shop_settings.ShopSettingsTest.test_geometry_and_fixed_save_at_reference_sizes"
EXPECTED = [
    "tests.test_ui_installments.InstallmentsUiTest.test_bad_terms_block_approval_without_crashing",
    "tests.test_ui_installments.InstallmentsUiTest.test_dialog_previews_and_the_button_exists_without_posting",
    "tests.test_ui_installments.InstallmentsUiTest.test_form_opens_with_a_live_schedule",
    "tests.test_ui_installments.InstallmentsUiTest.test_guarantor_fields_appear_only_when_asked",
    "tests.test_ui_installments.InstallmentsUiTest.test_list_counts_invoices_waiting_for_a_contract",
    "tests.test_ui_installments.InstallmentsUiTest.test_missing_national_id_is_refused_by_the_engine",
    "tests.test_ui_installments.InstallmentsUiTest.test_monthly_tax_totals_and_remaining_column_match_the_schedule",
    "tests.test_ui_installments.InstallmentsUiTest.test_no_waiting_invoice_uses_a_nonblocking_central_notification",
    "tests.test_ui_installments.InstallmentsUiTest.test_posted_contract_preview_has_central_schedule",
    "tests.test_ui_installments.InstallmentsUiTest.test_posting_returns_to_the_list_and_counts_the_contract",
    "tests.test_ui_installments.InstallmentsUiTest.test_reverse_dialog_reverses_the_latest_month_and_the_button_is_shown",
    "tests.test_ui_installments.InstallmentsUiTest.test_schedule_follows_the_terms",
    "tests.test_ui_installments.InstallmentsUiTest.test_tax_collection_choice_changes_the_figures_and_is_stored_in_the_contract",
    "tests.test_ui_installments.InstallmentsUiTest.test_tax_collection_choice_is_absent_while_the_tax_is_off",
    "tests.test_ui_installments.PosToContractTest.test_instalment_method_is_offered_and_hides_the_cash_box",
    "tests.test_ui_installments.PosToContractTest.test_instalment_sale_without_a_customer_is_refused",
    "tests.test_ui_installments.PosToContractTest.test_posting_on_instalments_asks_for_a_contract",
    "tests.test_ui_item_vat.ItemVatDialogTest.test_disabled_form_preserves_saved_vat",
    "tests.test_ui_item_vat.ItemVatDialogTest.test_enabled_controls_follow_treatment_and_save_explicit_change",
    "tests.test_ui_item_vat.ItemVatDialogTest.test_non_manager_sees_read_only_vat_even_with_item_permissions",
    "tests.test_ui_reports_header.ReportsHeaderWidthTest.test_reports_header_fits_at_1366_with_a_custom_range",
    "tests.test_ui_sale_return_vat.SaleReturnUiTest.test_bulk_clear_keeps_conditions_and_disables_approval",
    "tests.test_ui_sale_return_vat.SaleReturnUiTest.test_fixed_footer_and_screen_bounds_with_offset_parent",
    "tests.test_ui_sale_return_vat.SaleReturnUiTest.test_legacy_invoice_hides_tax_even_when_tax_enabled_now",
    "tests.test_ui_sale_return_vat.SaleReturnUiTest.test_open_quantity_editor_is_committed_before_approval",
    "tests.test_ui_sale_return_vat.SaleReturnUiTest.test_quantity_tax_and_post_match_original_after_disabling_vat",
    "tests.test_ui_sale_return_vat.SaleReturnUiTest.test_stale_preview_is_refused_atomically",
    "tests.test_ui_sale_return_vat.SaleReturnUiTest.test_taxable_interest_return_is_blocked_in_preview",
    "tests.test_ui_sales.SaleReturnUiTest.test_available_shrinks_after_a_line_is_added",
    "tests.test_ui_sales.SaleReturnUiTest.test_dialog_posts_a_return_and_shows_its_value",
    "tests.test_ui_sales.SaleReturnUiTest.test_dialog_refuses_empty_and_short_reason",
    "tests.test_ui_sales.SaleReturnUiTest.test_page_shows_return_button_only_with_permission",
    "tests.test_ui_sales.SalesUiTest.test_customer_found_by_typed_name_or_mobile",
    "tests.test_ui_sales.SalesUiTest.test_customer_stats_counts_previous_sales",
    "tests.test_ui_sales.SalesUiTest.test_dialog_posts_service_sale_through_engine",
    "tests.test_ui_sales.SalesUiTest.test_dialog_refuses_empty_invoice",
    "tests.test_ui_sales.SalesUiTest.test_item_search_popup_finds_matches",
    "tests.test_ui_sales.SalesUiTest.test_line_discount_cannot_exceed_line_value",
    "tests.test_ui_sales.SalesUiTest.test_number_shown_live_before_posting",
    "tests.test_ui_sales.SalesUiTest.test_page_builds_and_counts_zero_sales",
    "tests.test_ui_sales.SalesUiTest.test_pos_design_tabs_change_and_cancel",
    "tests.test_ui_sales.SalesUiTest.test_remove_row_updates_total",
    "tests.test_ui_shell.NavDataTest.test_nav_entries",
    "tests.test_ui_shell.ShellTest.test_every_entry_fits_with_the_logo_at_1366x768_and_125_percent",
    "tests.test_ui_shell.ShellTest.test_hidden_dashboard_does_not_reload_until_shown_again",
    "tests.test_ui_shell.ShellTest.test_live_window_exits_cleanly",
    "tests.test_ui_shell.ShellTest.test_navigation",
    "tests.test_ui_shell.ShellTest.test_rtl_and_pages",
    "tests.test_ui_shell.ShellTest.test_sidebar_collapse_persists",
    "tests.test_ui_shell.ShellTest.test_sidebar_shows_the_logo_in_proportion_and_hides_it_when_collapsed",
    "tests.test_ui_shell.ShellTest.test_theme_persists"
]


def describe(widgets):
    return dict(sorted(Counter(value["class"] for value in widgets.values()).items()))


def main():
    assert __version__ == qVersion() == "6.12.0"
    discovered = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    weights = json.loads(WEIGHTS.read_text(encoding="utf-8"))["weights"]["ubuntu-latest"]
    plan, _ = make_plan(list(iter_tests(discovered)), 5, weights)
    ids = [test.id() for test in plan[0]]
    start, end = ids.index(EXPECTED[0]), ids.index(TARGET)
    assert ids[start:end] == EXPECTED, "The recorded shard sequence changed"
    app = get_app()
    assert not snapshot(app), "Unexpected initial top-level widgets"
    print("PLAN_VERIFIED", len(EXPECTED), "target_not_executed", TARGET, flush=True)
    observed = []
    installment_roots = {}
    first_clear = None

    class BoundaryResult(unittest.TextTestResult):
        def stopTest(self, test):
            nonlocal first_clear
            super().stopTest(test)
            name = test.id()
            current = snapshot(app)
            if name.startswith("tests.test_ui_installments."):
                installment_roots.update(current)
            surviving = {
                key: value for key, value in current.items()
                if key in installment_roots
                and value["class"] == installment_roots[key]["class"]
            }
            if installment_roots and not surviving and first_clear is None:
                first_clear = name
            observed.append(name)
            print("BOUNDARY", json.dumps({
                "test": name,
                "top_levels": describe(current),
                "installment_address_matches": describe(surviving),
            }), flush=True)

    result = unittest.TextTestRunner(verbosity=2, resultclass=BoundaryResult).run(
        unittest.TestSuite(plan[0][start:end])
    )
    final = snapshot(app)
    print("FINAL_BEFORE_TARGET", json.dumps({
        "top_levels": describe(final),
        "first_empty_installment_match": first_clear,
        "observed": len(observed),
    }), flush=True)
    success = result.wasSuccessful() and not result.skipped and observed == EXPECTED
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0 if success else 1)


if __name__ == "__main__":
    main()
