# Graph Report - morv  (2026-12-01)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 3985 nodes · 8590 edges · 222 communities (120 shown, 102 thin omitted)
- Extraction: 94% EXTRACTED · 6% INFERRED · 0% AMBIGUOUS · INFERRED: 496 edges (avg confidence: 0.93)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `61dba654`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- Community 0
- Community 1
- Community 2
- Community 3
- Community 4
- Community 5
- Community 6
- Community 7
- Community 8
- Community 9
- Community 10
- Community 11
- Community 12
- Community 13
- Community 14
- Community 15
- Community 16
- Community 17
- Community 18
- Community 19
- Community 20
- Community 21
- Community 23
- Community 24
- Community 25
- Community 26
- Community 27
- Community 29
- Community 30
- Community 32
- Community 33
- Community 34
- Community 35
- Community 36
- Community 37
- Community 38
- Community 39
- Community 40
- Community 41
- Community 42
- Community 43
- Community 44
- Community 45
- Community 46
- Community 47
- Community 48
- Community 49
- Community 50
- Community 51
- Community 52
- Community 53
- Community 54
- Community 55
- Community 56
- Community 57
- Community 58
- Community 59
- Community 60
- Community 61
- Community 62
- Community 63
- Community 64
- Community 65
- Community 66
- Community 67
- Community 68
- Community 69
- Community 70
- Community 71
- Community 72
- Community 73
- Community 74
- Community 75
- Community 76
- Community 77
- Community 78
- Community 79
- Community 80
- Community 81
- Community 82
- Community 83
- Community 84
- Community 85
- Community 86
- Community 87
- Community 88
- Community 89
- Community 90
- Community 91
- Community 92
- Community 93
- Community 94
- Community 95
- Community 96
- Community 97
- Community 98
- Community 99
- Community 100
- Community 101
- Community 102
- Community 103
- Community 104
- Community 105
- Community 106
- Community 107
- Community 108
- Community 109
- Community 110
- Community 111
- Community 112
- Community 113
- Community 114
- Community 115
- Community 116
- Community 117
- Community 118
- Community 119
- Community 120
- Community 121
- Community 122
- Community 123
- Community 124
- Community 126
- Community 127
- Community 129
- Community 130
- Community 131
- Community 132
- Community 134
- Community 135
- Community 136
- Community 137
- Community 138
- Community 141
- Community 142
- Community 143
- Community 144
- Community 145
- Community 146
- Community 147
- Community 149
- Community 150
- Community 151
- Community 152
- Community 153
- Community 154
- Community 155
- Community 156
- Community 157
- Community 158
- Community 159
- Community 160
- Community 161
- Community 162
- Community 163
- Community 165
- Community 166
- Community 167
- Community 168
- Community 169
- Community 170
- Community 172
- Community 173
- Community 174
- Community 175
- Community 176
- Community 177
- Community 178
- Community 179
- Community 180
- Community 181
- Community 182
- Community 183
- Community 184
- Community 185
- Community 186
- Community 187
- Community 188
- Community 189
- Community 190
- Community 191
- Community 192
- Community 193
- Community 195

## God Nodes (most connected - your core abstractions)
1. `PosPage` - 71 edges
2. `Modal` - 68 edges
3. `ListPage` - 53 edges
4. `MainWindow` - 47 edges
5. `users` - 46 edges
6. `PurchaseForm` - 44 edges
7. `WhatsAppError` - 43 edges
8. `RfqError` - 37 edges
9. `journal_entries` - 36 edges
10. `MoneyError` - 34 edges

## Surprising Connections (you probably didn't know these)
- `_vat_change()` --uses--> `MoneyError`  [INFERRED]
  infra/items.py → core/money.py
- `compute_sale_totals()` --uses--> `MoneyError`  [INFERRED]
  infra/sales.py → core/money.py
- `CustomerStatementDialog` --uses--> `MoneyError`  [INFERRED]
  ui/customer_statement_dialog.py → core/money.py
- `CustomerDialog` --uses--> `MoneyError`  [INFERRED]
  ui/customers_page.py → core/money.py
- `_money()` --uses--> `MoneyError`  [INFERRED]
  ui/defective_dialogs.py → core/money.py

## Import Cycles
- None detected.

## Communities (222 total, 102 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.07
Nodes (46): _band(), body_html(), _contact_bar(), content_px(), Document, document_html(), footer_html(), _gap() (+38 more)

### Community 1 - "Community 1"
Cohesion: 0.06
Nodes (67): items, cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_layers, cost_layers_fixed (+59 more)

### Community 2 - "Community 2"
Cohesion: 0.05
Nodes (7): _extra_spec(), _ItemPopup, ItemSearch, _amount_or_percent_row(), PurchaseForm, PurchasesPage, _resolve_amount_or_percent()

### Community 3 - "Community 3"
Cohesion: 0.06
Nodes (30): applied(), _checksum(), current_version(), load_migrations(), migrate(), Migration, MigrationError, pending() (+22 more)

### Community 4 - "Community 4"
Cohesion: 0.06
Nodes (33): _check_backing(), DepositError, _digest(), history(), _key(), _lines(), _post(), post_document() (+25 more)

### Community 5 - "Community 5"
Cohesion: 0.07
Nodes (30): _account_ok(), add_partner(), close_and_hand_over(), _digest(), expense_accounts(), _key(), list_partners(), movement_info() (+22 more)

### Community 6 - "Community 6"
Cohesion: 0.05
Nodes (18): _clean(), create(), delete(), _duplicate(), get(), has_documents(), Supplier, SupplierError (+10 more)

### Community 7 - "Community 7"
Cohesion: 0.07
Nodes (24): _defective_value(), _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total() (+16 more)

### Community 8 - "Community 8"
Cohesion: 0.07
Nodes (54): rfq_invites, rfq_invites_append_open, rfq_invites_no_delete, rfq_invites_no_update, rfq_invites_supplier, rfq_lines, rfq_lines_append_open, rfq_lines_item (+46 more)

### Community 9 - "Community 9"
Cohesion: 0.07
Nodes (18): _clean(), create(), Customer, CustomerError, delete(), _duplicate(), _from_row(), get() (+10 more)

### Community 10 - "Community 10"
Cohesion: 0.07
Nodes (29): calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end(), _next_month() (+21 more)

### Community 11 - "Community 11"
Cohesion: 0.07
Nodes (26): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+18 more)

### Community 12 - "Community 12"
Cohesion: 0.10
Nodes (33): is_complete(), run_first_setup(), SetupError, _active_managers(), audit(), AuthError, change_own_password(), check_new_user() (+25 more)

### Community 13 - "Community 13"
Cohesion: 0.06
Nodes (5): CollectPage, ContractForm, ContractsPage, InstallmentsPage, _RowsWithKpis

### Community 14 - "Community 14"
Cohesion: 0.09
Nodes (26): AdjustLine, _digest(), _entry_lines(), _gain_cost(), _gain_writedown(), history(), link_gains(), _new_header() (+18 more)

### Community 15 - "Community 15"
Cohesion: 0.10
Nodes (24): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), opening_of() (+16 more)

### Community 16 - "Community 16"
Cohesion: 0.09
Nodes (25): account_statement(), _bp_text(), build(), credit_aging(), daily_sales(), expenses(), income(), installment_aging() (+17 more)

### Community 17 - "Community 17"
Cohesion: 0.12
Nodes (26): authorize(), classify(), _common(), DefectiveError, _digest(), Disposal, has_later(), impair() (+18 more)

### Community 18 - "Community 18"
Cohesion: 0.13
Nodes (31): _apply(), approve(), cancel(), _check_history(), _close(), _close_requests(), _commercial_gate(), _day() (+23 more)

### Community 19 - "Community 19"
Cohesion: 0.09
Nodes (38): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+30 more)

### Community 23 - "Community 23"
Cohesion: 0.11
Nodes (22): _b64(), _check_ring(), _derive(), fingerprint(), _hash_file(), matches(), new_keyring(), _open_body() (+14 more)

### Community 24 - "Community 24"
Cohesion: 0.09
Nodes (6): MultiPartySearch, PartyInfoStrip, PartyPopup, PartySearch, phone_query(), icon_button()

### Community 26 - "Community 26"
Cohesion: 0.10
Nodes (4): _cell_text(), ReportsPage, done(), _Rows

### Community 27 - "Community 27"
Cohesion: 0.12
Nodes (15): cancel(), _digest(), drifted(), gaps(), history(), _key(), latest(), program_balance() (+7 more)

### Community 29 - "Community 29"
Cohesion: 0.10
Nodes (3): DashboardPage, on_done(), LineChart

### Community 30 - "Community 30"
Cohesion: 0.14
Nodes (22): _allocate_freight(), _check_items(), _Checked, compute_allocations(), compute_line_taxes(), last_cost(), _legacy_payload_hash(), LineAllocation (+14 more)

### Community 32 - "Community 32"
Cohesion: 0.08
Nodes (6): InterestRecognitionDialog, CustomFieldDialog, LotPriceDialog, Modal, ReverseOpeningDialog, ReverseDialog

### Community 33 - "Community 33"
Cohesion: 0.14
Nodes (15): day(), decode_line(), decode_terms(), Discount, encode(), integer(), OrderDiscount, period() (+7 more)

### Community 34 - "Community 34"
Cohesion: 0.09
Nodes (10): ButtonHighlight, ControlFeedback, install(), apply(), available_fonts(), colors(), load_bundled_fonts(), palette() (+2 more)

### Community 35 - "Community 35"
Cohesion: 0.11
Nodes (26): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+18 more)

### Community 36 - "Community 36"
Cohesion: 0.10
Nodes (27): cost_allocations_no_delete, cost_allocations_no_update, stock_movements_no_delete, stock_movements_no_update, active_opening_lines, opening_balance_lines, opening_balance_lines_customer, opening_balance_lines_no_delete (+19 more)

### Community 37 - "Community 37"
Cohesion: 0.12
Nodes (18): available_lots(), book_value(), check_picks(), _check_picks(), consume_layer(), consumption_lines(), has_column(), has_release() (+10 more)

### Community 38 - "Community 38"
Cohesion: 0.17
Nodes (21): apply_card(), card_state(), _card_state(), CardConsent, check_card(), _check_recipient(), Consent, consented_phones() (+13 more)

### Community 39 - "Community 39"
Cohesion: 0.12
Nodes (26): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, customers, customers_name_norm, item_attrs, item_attrs_key_value, item_fields (+18 more)

### Community 40 - "Community 40"
Cohesion: 0.11
Nodes (4): price_basket(), CompareDialog, CompareModel, Row

### Community 41 - "Community 41"
Cohesion: 0.14
Nodes (17): _check_installment_vat(), _defective_sale_parts(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _open_request(), _Part, _payload_hash() (+9 more)

### Community 43 - "Community 43"
Cohesion: 0.10
Nodes (25): journal_entries, journal_entries_no_delete, journal_entries_no_update, journal_entries_source, journal_lines, journal_lines_account, journal_lines_no_delete, journal_lines_no_update (+17 more)

### Community 44 - "Community 44"
Cohesion: 0.23
Nodes (24): RfqError, _append_request(), cancel_request(), _current(), get_quote(), get_request(), _hash(), invited_responses() (+16 more)

### Community 45 - "Community 45"
Cohesion: 0.15
Nodes (18): _document(), export_pdf(), export_xlsx(), band(), put(), text_height(), _footer_html(), _header_html() (+10 more)

### Community 46 - "Community 46"
Cohesion: 0.13
Nodes (16): build_plan(), compare_offers(), Issue, line_issues(), Need, _need_map(), Offer, offer_issues() (+8 more)

### Community 47 - "Community 47"
Cohesion: 0.10
Nodes (3): BackupStatus, snapshot(), request_table()

### Community 48 - "Community 48"
Cohesion: 0.17
Nodes (16): check(), clean(), _clean_identity(), _clean_print(), load(), put(), _put_fields(), save() (+8 more)

### Community 49 - "Community 49"
Cohesion: 0.09
Nodes (5): prepare_sale_preview(), sale_recipient(), SalePreview, SaleRecipient, placeholder()

### Community 50 - "Community 50"
Cohesion: 0.15
Nodes (23): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_purchase_return, cost_allocations_return, purchase_return_lines (+15 more)

### Community 52 - "Community 52"
Cohesion: 0.13
Nodes (10): _digest(), _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek(), save_dek(), history() (+2 more)

### Community 53 - "Community 53"
Cohesion: 0.14
Nodes (21): accounts, app_meta, backup_runs, backup_runs_time, settings, backup_runs_time, partners, partners_no_delete (+13 more)

### Community 54 - "Community 54"
Cohesion: 0.21
Nodes (14): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+6 more)

### Community 55 - "Community 55"
Cohesion: 0.15
Nodes (13): _check_customer(), _check_items(), _check_pricing(), compute_sale_totals(), next_number_preview(), _payload_hash(), post_sale(), PostedSale (+5 more)

### Community 56 - "Community 56"
Cohesion: 0.14
Nodes (10): add_table(), details(), is_atomic_value(), metrics(), note(), records(), section(), _summary_cell_text() (+2 more)

### Community 57 - "Community 57"
Cohesion: 0.16
Nodes (12): is_current(), _layer(), _nonneg(), nrv_unit(), NrvError, Restore, restore_on_return(), return_parts() (+4 more)

### Community 58 - "Community 58"
Cohesion: 0.12
Nodes (9): parse_percent(), reserve_for(), ShareError, split(), _int(), purchase_line_split(), resolve_rate(), split_inclusive() (+1 more)

### Community 59 - "Community 59"
Cohesion: 0.12
Nodes (7): hash_password(), new_recovery_key(), verify_password(), PostedReversal, ReversalError, reverse(), reversible()

### Community 60 - "Community 60"
Cohesion: 0.14
Nodes (13): collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract(), invoices_without_contract() (+5 more)

### Community 61 - "Community 61"
Cohesion: 0.09
Nodes (5): DocumentEditor, PurchaseReturnEditor, QuantityEditor, ReceiveEditor, ReturnEditor

### Community 62 - "Community 62"
Cohesion: 0.15
Nodes (13): _cannot_open(), main(), do_logout(), do_restore(), _scheduled(), _scheduled_done(), show_login(), _mark() (+5 more)

### Community 63 - "Community 63"
Cohesion: 0.15
Nodes (18): audit_log, audit_log_time, backup_runs_new, user_permissions, users, journal_entries_period_locked, period_locks, period_locks_no_delete (+10 more)

### Community 65 - "Community 65"
Cohesion: 0.17
Nodes (10): _cell(), _csv_head(), _csv_row(), journal(), _journal_count(), journal_csv(), _journal_groups(), _publish() (+2 more)

### Community 66 - "Community 66"
Cohesion: 0.19
Nodes (16): change_backup_password(), _checked_device_dek(), device_dek(), device_key_state(), health(), _keyring(), off_device_state(), _parse() (+8 more)

### Community 67 - "Community 67"
Cohesion: 0.18
Nodes (10): _apply_pragmas(), db_path(), _is_empty(), NestedTransaction, open_db(), open_reader(), read_app_id(), read_snapshot() (+2 more)

### Community 69 - "Community 69"
Cohesion: 0.18
Nodes (11): collect_payment(), ContractError, Guarantor, _hash(), _payment_hash(), post_contract(), PostedContract, PostedPayment (+3 more)

### Community 70 - "Community 70"
Cohesion: 0.20
Nodes (11): blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period(), Locked, LockError, _require() (+3 more)

### Community 71 - "Community 71"
Cohesion: 0.13
Nodes (11): ask(), chip(), confirm_discard_invoice(), field_label(), form(), kbd(), kpi_tile(), kv_row() (+3 more)

### Community 72 - "Community 72"
Cohesion: 0.12
Nodes (4): _HistoryModel, ReportModel, PriceHistoryDialog, TupleModel

### Community 76 - "Community 76"
Cohesion: 0.15
Nodes (4): _Receiver, run_async(), wait_all(), _Worker

### Community 77 - "Community 77"
Cohesion: 0.16
Nodes (8): compute(), customer_figures(), financing_base(), _half_up(), InterestTax, InterestTaxError, split_monthly(), quote()

### Community 78 - "Community 78"
Cohesion: 0.20
Nodes (13): BackupError, _discard(), _fsync(), _fsync_dir(), _has_users(), _keep_damaged(), _protect_restored_consents(), restore_file() (+5 more)

### Community 79 - "Community 79"
Cohesion: 0.23
Nodes (15): BackupInfo, BackupResult, copy_to_usb(), create_backup(), is_encryption_ready(), list_backups(), _now_s(), prune() (+7 more)

### Community 80 - "Community 80"
Cohesion: 0.19
Nodes (16): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+8 more)

### Community 81 - "Community 81"
Cohesion: 0.16
Nodes (9): approve(), AwardSaved, _basket_snapshot(), cancel_award(), _effective(), get_awards(), _last_award(), load_inputs() (+1 more)

### Community 82 - "Community 82"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 83 - "Community 83"
Cohesion: 0.21
Nodes (9): _check(), installment_tax_active(), last_change(), load(), needs_confirmation(), save(), _stored(), TaxSettings (+1 more)

### Community 84 - "Community 84"
Cohesion: 0.11
Nodes (7): action_row(), activate_button(), danger_button(), deferred_button(), InvoiceTotal, menu_button(), primary_button()

### Community 85 - "Community 85"
Cohesion: 0.21
Nodes (3): alert_notice(), alert_text(), AlertCenter

### Community 88 - "Community 88"
Cohesion: 0.15
Nodes (6): _basket(), convert(), Converted, _pieces(), receivable(), _share()

### Community 89 - "Community 89"
Cohesion: 0.24
Nodes (8): _closed_month_end(), evaluate(), _has_generation(), PostedRecognition, recognise_in_tx(), recognise_month(), RecognitionError, _schedule_hash()

### Community 91 - "Community 91"
Cohesion: 0.18
Nodes (4): ClassifyDialog, _money(), _SegmentForm, ValueDialog

### Community 93 - "Community 93"
Cohesion: 0.13
Nodes (3): _button(), SessionPanel, StatusLed

### Community 94 - "Community 94"
Cohesion: 0.16
Nodes (3): _cost_ok(), LotsPage, StockPage

### Community 95 - "Community 95"
Cohesion: 0.17
Nodes (6): size_search_key(), mobile(), national_id(), suggest_item_code(), tire_size(), ValidationError

### Community 96 - "Community 96"
Cohesion: 0.20
Nodes (8): chat_url(), normalize_phone(), render_message(), replace(), WhatsAppError, load(), reminder_phone(), save()

### Community 97 - "Community 97"
Cohesion: 0.21
Nodes (11): configured_message(), confirmed_phone(), parse_reminder_offsets(), preview_fields(), preview_template(), require_enabled(), require_reminder_consent(), validate_config() (+3 more)

### Community 98 - "Community 98"
Cohesion: 0.21
Nodes (13): defective_stock, defective_stock_frozen_columns, defective_stock_item, defective_stock_no_delete, defective_disposal_lines, defective_disposal_lines_immutable, defective_disposal_lines_no_delete, defective_disposal_lines_range (+5 more)

### Community 99 - "Community 99"
Cohesion: 0.20
Nodes (7): allowed_prices(), base_prices(), effective(), get(), LotPriceError, set_prices(), tier_price()

### Community 104 - "Community 104"
Cohesion: 0.21
Nodes (7): allocate(), MoneyError, parse_money(), percent_of(), to_latin(), norm_ar(), scanner_fix()

### Community 106 - "Community 106"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 107 - "Community 107"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 108 - "Community 108"
Cohesion: 0.22
Nodes (8): account_balance(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry(), unbalanced_entries(), valid_date()

### Community 109 - "Community 109"
Cohesion: 0.14
Nodes (6): ask(), Confirm, _ContentFitFilter, info(), Message, SectionedFormModal

### Community 113 - "Community 113"
Cohesion: 0.19
Nodes (4): AppearanceTab, AuditTab, ShortcutsTab, _table()

### Community 114 - "Community 114"
Cohesion: 0.18
Nodes (3): temporary_pdf(), icon(), svg_file()

### Community 115 - "Community 115"
Cohesion: 0.23
Nodes (7): cumulative(), limits(), replay(), Segment, segments(), unit_values(), ex_vat()

### Community 116 - "Community 116"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 117 - "Community 117"
Cohesion: 0.29
Nodes (12): inventory_writedown_lines, inventory_writedown_lines_layer, inventory_writedown_lines_no_delete, inventory_writedown_lines_no_update, inventory_writedowns, inventory_writedowns_final, inventory_writedowns_identity, inventory_writedowns_new_valuation (+4 more)

### Community 118 - "Community 118"
Cohesion: 0.17
Nodes (6): disposal_lines(), history(), _like(), origin(), rows(), totals()

### Community 119 - "Community 119"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 120 - "Community 120"
Cohesion: 0.18
Nodes (4): acquire(), release_all(), _try_lock(), setup_logging()

### Community 123 - "Community 123"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 124 - "Community 124"
Cohesion: 0.26
Nodes (7): account_names(), balances(), count(), EntryView, get_entry(), movements(), _where()

### Community 127 - "Community 127"
Cohesion: 0.18
Nodes (3): CustomerDocumentsDialog, ReverseDepositDialog, ReverseReceiptDialog

### Community 130 - "Community 130"
Cohesion: 0.20
Nodes (3): TempPasswordDialog, ltr_edit(), PasswordEdit

### Community 132 - "Community 132"
Cohesion: 0.25
Nodes (4): apply(), BackfillError, Plan, plan()

### Community 136 - "Community 136"
Cohesion: 0.25
Nodes (3): sale_attachment(), SaleWhatsAppPreview, _save_pdf()

### Community 137 - "Community 137"
Cohesion: 0.20
Nodes (4): _ContainsCompleter, search_completer(), searchable_edit(), trail_icon()

### Community 142 - "Community 142"
Cohesion: 0.33
Nodes (5): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units()

### Community 143 - "Community 143"
Cohesion: 0.28
Nodes (4): allocate(), check_payments(), Payment, SaleRuleError

### Community 146 - "Community 146"
Cohesion: 0.28
Nodes (3): _qty(), RepairDialog, _today_edit()

### Community 155 - "Community 155"
Cohesion: 0.36
Nodes (4): Statement, statement(), StatementRow, unassigned()

### Community 156 - "Community 156"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 157 - "Community 157"
Cohesion: 0.50
Nodes (5): backups_dir(), data_dir(), db_path(), logs_dir(), looks_synced_or_network()

### Community 158 - "Community 158"
Cohesion: 0.32
Nodes (3): get_invoice(), InvoiceLine, InvoiceView

### Community 159 - "Community 159"
Cohesion: 0.43
Nodes (3): SaleLineIn, SellDialog, post()

### Community 160 - "Community 160"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 167 - "Community 167"
Cohesion: 0.43
Nodes (3): events(), reconcile(), record_in_tx()

### Community 168 - "Community 168"
Cohesion: 0.38
Nodes (3): _like(), lots(), summary()

### Community 173 - "Community 173"
Cohesion: 0.48
Nodes (3): field(), Field, ro_field()

### Community 174 - "Community 174"
Cohesion: 0.47
Nodes (3): DotError, mfg_key(), parse_dot()

### Community 175 - "Community 175"
Cohesion: 0.60
Nodes (5): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date

### Community 176 - "Community 176"
Cohesion: 0.40
Nodes (3): account_choices(), param_choices(), vat()

### Community 180 - "Community 180"
Cohesion: 0.70
Nodes (4): bank_reconciliations, bank_reconciliations_no_delete, bank_reconciliations_no_update, bank_reconciliations_one_per_date

### Community 181 - "Community 181"
Cohesion: 0.70
Nodes (4): customer_deposits, customer_deposits_no_delete, customer_deposits_no_update, idx_customer_deposits_customer

## Knowledge Gaps
- **102 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Modal` connect `Community 32` to `Community 0`, `Community 130`, `Community 3`, `Community 5`, `Community 6`, `Community 134`, `Community 136`, `Community 9`, `Community 11`, `Community 145`, `Community 147`, `Community 149`, `Community 22`, `Community 150`, `Community 151`, `Community 154`, `Community 27`, `Community 165`, `Community 172`, `Community 51`, `Community 186`, `Community 189`, `Community 190`, `Community 68`, `Community 85`, `Community 87`, `Community 90`, `Community 91`, `Community 100`, `Community 102`, `Community 109`, `Community 127`?**
  _High betweenness centrality (0.050) - this node is a cross-community bridge._
- **Are the 14 inferred relationships involving `PosPage` (e.g. with `MoneyError` and `SaleError`) actually correct?**
  _`PosPage` has 14 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.06630211893369788 - nodes in this community are weakly interconnected._
- **Why does `PosPage` connect `Community 92` to `Community 128`, `Community 2`, `Community 138`, `Community 139`, `Community 140`, `Community 141`, `Community 20`, `Community 24`, `Community 25`, `Community 159`, `Community 164`, `Community 165`, `Community 55`, `Community 64`, `Community 84`, `Community 104`, `Community 111`, `Community 121`, `Community 125`?**
  _High betweenness centrality (0.048) - this node is a cross-community bridge._
- **Are the 3 inferred relationships involving `Modal` (e.g. with `Notice` and `RfqPage`) actually correct?**
  _`Modal` has 3 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.05712050078247261 - nodes in this community are weakly interconnected._
- **Why does `MainWindow` connect `Community 25` to `Community 2`, `Community 3`, `Community 6`, `Community 9`, `Community 75`, `Community 28`, `Community 13`, `Community 92`, `Community 112`, `Community 110`, `Community 93`, `Community 85`, `Community 185`, `Community 26`, `Community 188`, `Community 29`, `Community 62`?**
  _High betweenness centrality (0.046) - this node is a cross-community bridge._