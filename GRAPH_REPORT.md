# Graph Report - morv  (2026-12-03)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 4348 nodes · 9450 edges · 229 communities (126 shown, 103 thin omitted)
- Extraction: 94% EXTRACTED · 6% INFERRED · 0% AMBIGUOUS · INFERRED: 582 edges (avg confidence: 0.93)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `23d8c686`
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
- Community 12
- Community 14
- Community 15
- Community 16
- Community 17
- Community 18
- Community 19
- Community 20
- Community 21
- Community 22
- Community 23
- Community 24
- Community 25
- Community 26
- Community 27
- Community 28
- Community 29
- Community 30
- Community 31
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
- Community 123
- Community 124
- Community 125
- Community 126
- Community 127
- Community 128
- Community 129
- Community 130
- Community 131
- Community 132
- Community 133
- Community 134
- Community 135
- Community 136
- Community 137
- Community 138
- Community 139
- Community 140
- Community 141
- Community 142
- Community 143
- Community 144
- Community 145
- Community 146
- Community 147
- Community 148
- Community 149
- Community 151
- Community 152
- Community 153
- Community 154
- Community 155
- Community 156
- Community 157
- Community 158
- Community 160
- Community 161
- Community 162
- Community 163
- Community 164
- Community 165
- Community 166
- Community 167
- Community 168
- Community 169
- Community 170
- Community 171
- Community 172
- Community 173
- Community 174
- Community 175
- Community 176
- Community 177
- Community 178
- Community 179
- Community 180
- Community 182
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
- Community 194
- Community 195
- Community 196
- Community 197
- Community 198
- Community 199
- Community 200
- Community 201

## God Nodes (most connected - your core abstractions)
1. `Modal` - 71 edges
2. `PosPage` - 71 edges
3. `WhatsAppError` - 65 edges
4. `WorkspaceEditor` - 58 edges
5. `ListPage` - 53 edges
6. `RfqError` - 52 edges
7. `users` - 50 edges
8. `PurchaseForm` - 47 edges
9. `MainWindow` - 47 edges
10. `DateEdit` - 37 edges

## Surprising Connections (you probably didn't know these)
- `read_terms()` --uses--> `Discount`  [INFERRED]
  ui/rfq_fields.py → core/rfq.py
- `context()` --uses--> `RfqError`  [INFERRED]
  infra/rfq_identity.py → core/rfq.py
- `enabled()` --uses--> `RfqError`  [INFERRED]
  infra/rfq_identity.py → core/rfq.py
- `prepare()` --uses--> `RfqError`  [INFERRED]
  infra/rfq_identity.py → core/rfq.py
- `can_preview_statement()` --uses--> `WhatsAppError`  [INFERRED]
  ui/whatsapp_documents.py → core/whatsapp.py

## Import Cycles
- None detected.

## Communities (229 total, 103 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.06
Nodes (48): _band(), body_html(), _contact_bar(), content_px(), Document, document_html(), footer_html(), _gap() (+40 more)

### Community 1 - "Community 1"
Cohesion: 0.06
Nodes (5): _extra_spec(), _ItemPopup, ItemSearch, QuoteFields, WorkspaceEditor

### Community 2 - "Community 2"
Cohesion: 0.06
Nodes (5): InvoiceLineTable, _amount_or_percent_row(), PurchaseForm, PurchasesPage, _resolve_amount_or_percent()

### Community 3 - "Community 3"
Cohesion: 0.05
Nodes (61): cost_layers, cost_layers_fixed, cost_layers_no_delete, cost_layers_open, stock_lots, stock_lots_fixed, stock_lots_item, stock_lots_no_delete (+53 more)

### Community 4 - "Community 4"
Cohesion: 0.07
Nodes (31): _account_ok(), add_partner(), close_and_hand_over(), _digest(), expense_accounts(), _key(), list_partners(), movement_info() (+23 more)

### Community 5 - "Community 5"
Cohesion: 0.06
Nodes (29): applied(), _checksum(), current_version(), load_migrations(), migrate(), Migration, MigrationError, pending() (+21 more)

### Community 6 - "Community 6"
Cohesion: 0.06
Nodes (31): hash_password(), new_recovery_key(), verify_password(), _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek() (+23 more)

### Community 7 - "Community 7"
Cohesion: 0.06
Nodes (5): opener_button(), icon(), ChartPoint, party_field(), can_preview_statement()

### Community 8 - "Community 8"
Cohesion: 0.05
Nodes (18): _clean(), create(), delete(), _duplicate(), get(), has_documents(), Supplier, SupplierError (+10 more)

### Community 9 - "Community 9"
Cohesion: 0.07
Nodes (24): _defective_value(), _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total() (+16 more)

### Community 10 - "Community 10"
Cohesion: 0.06
Nodes (12): SaleLineIn, ClassifyDialog, _money(), _qty(), RepairDialog, _SegmentForm, SellDialog, post() (+4 more)

### Community 12 - "Community 12"
Cohesion: 0.06
Nodes (7): CollectPage, ContractForm, ContractsPage, InstallmentsPage, _RowsWithKpis, ReminderWhatsAppPreview, _row_label()

### Community 14 - "Community 14"
Cohesion: 0.07
Nodes (18): _clean(), create(), Customer, CustomerError, delete(), _duplicate(), _from_row(), get() (+10 more)

### Community 15 - "Community 15"
Cohesion: 0.07
Nodes (29): calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end(), _next_month() (+21 more)

### Community 16 - "Community 16"
Cohesion: 0.10
Nodes (33): is_complete(), run_first_setup(), SetupError, _active_managers(), audit(), AuthError, change_own_password(), check_new_user() (+25 more)

### Community 17 - "Community 17"
Cohesion: 0.08
Nodes (19): _check_installment_vat(), _defective_sale_parts(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _open_request(), _Part, _payload_hash() (+11 more)

### Community 18 - "Community 18"
Cohesion: 0.08
Nodes (23): applied_deposits(), cash_refunded(), collected_unrefunded(), customer_balance(), deposit_balance(), _digest(), history(), _key() (+15 more)

### Community 19 - "Community 19"
Cohesion: 0.09
Nodes (26): AdjustLine, _digest(), _entry_lines(), _gain_cost(), _gain_writedown(), history(), link_gains(), _new_header() (+18 more)

### Community 20 - "Community 20"
Cohesion: 0.06
Nodes (12): InterestRecognitionDialog, LotPriceDialog, ask(), Confirm, _ContentFitFilter, info(), Message, Modal (+4 more)

### Community 21 - "Community 21"
Cohesion: 0.09
Nodes (25): account_statement(), _bp_text(), build(), credit_aging(), daily_sales(), expenses(), income(), installment_aging() (+17 more)

### Community 22 - "Community 22"
Cohesion: 0.08
Nodes (38): customers, customers_name_norm, suppliers, suppliers_name_norm, customer_receipts, customer_receipts_no_delete, customer_receipts_no_update, idx_customer_receipts_customer (+30 more)

### Community 23 - "Community 23"
Cohesion: 0.12
Nodes (26): authorize(), classify(), _common(), DefectiveError, _digest(), Disposal, has_later(), impair() (+18 more)

### Community 24 - "Community 24"
Cohesion: 0.12
Nodes (33): BackupError, BackupInfo, BackupResult, change_backup_password(), _checked_device_dek(), copy_to_usb(), create_backup(), device_dek() (+25 more)

### Community 25 - "Community 25"
Cohesion: 0.13
Nodes (31): _apply(), approve(), cancel(), _check_history(), _close(), _close_requests(), _commercial_gate(), _day() (+23 more)

### Community 26 - "Community 26"
Cohesion: 0.09
Nodes (36): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, journal_entries, journal_entries_no_delete, journal_entries_no_update (+28 more)

### Community 28 - "Community 28"
Cohesion: 0.10
Nodes (34): stock_issues, stock_issues_no_delete, stock_issues_no_update, stock_issues_no_update, cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete (+26 more)

### Community 29 - "Community 29"
Cohesion: 0.10
Nodes (35): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+27 more)

### Community 30 - "Community 30"
Cohesion: 0.11
Nodes (36): comparison_cycles, comparison_cycles_has_inputs, comparison_cycles_new_open, comparison_cycles_no_delete, comparison_cycles_seal_only, comparison_match_availability_snapshot, comparison_match_valid, comparison_matches (+28 more)

### Community 31 - "Community 31"
Cohesion: 0.12
Nodes (23): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), opening_of() (+15 more)

### Community 32 - "Community 32"
Cohesion: 0.12
Nodes (24): post_invoice_with_payment(), PostedPurchase, _allocate_freight(), _check_items(), _Checked, compute_allocations(), compute_line_taxes(), last_cost() (+16 more)

### Community 34 - "Community 34"
Cohesion: 0.10
Nodes (4): _cell_text(), ReportsPage, done(), _Rows

### Community 35 - "Community 35"
Cohesion: 0.07
Nodes (3): BackupStatus, snapshot(), read_terms()

### Community 36 - "Community 36"
Cohesion: 0.12
Nodes (15): cancel(), _digest(), drifted(), gaps(), history(), _key(), latest(), program_balance() (+7 more)

### Community 37 - "Community 37"
Cohesion: 0.09
Nodes (34): rfq_award_balances, rfq_award_cancellations, rfq_award_cancellations_line, rfq_award_cancellations_no_delete, rfq_award_cancellations_no_update, rfq_award_cancellations_valid, rfq_award_lines, rfq_award_lines_no_delete (+26 more)

### Community 38 - "Community 38"
Cohesion: 0.10
Nodes (3): DashboardPage, on_done(), LineChart

### Community 39 - "Community 39"
Cohesion: 0.10
Nodes (17): allocate(), check_payments(), Payment, SaleRuleError, _check_customer(), _check_items(), _check_pricing(), compute_sale_totals() (+9 more)

### Community 40 - "Community 40"
Cohesion: 0.09
Nodes (10): ButtonHighlight, ControlFeedback, install(), apply(), available_fonts(), colors(), load_bundled_fonts(), palette() (+2 more)

### Community 41 - "Community 41"
Cohesion: 0.11
Nodes (31): rfq_invites, rfq_invites_append_open, rfq_invites_no_delete, rfq_invites_no_update, rfq_invites_supplier, rfq_lines, rfq_lines_append_open, rfq_lines_item (+23 more)

### Community 42 - "Community 42"
Cohesion: 0.11
Nodes (26): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+18 more)

### Community 43 - "Community 43"
Cohesion: 0.12
Nodes (18): available_lots(), book_value(), check_picks(), _check_picks(), consume_layer(), consumption_lines(), has_column(), has_release() (+10 more)

### Community 44 - "Community 44"
Cohesion: 0.08
Nodes (3): DocumentDraftDialog, DocumentTableDialog, _DraftFormScroll

### Community 45 - "Community 45"
Cohesion: 0.15
Nodes (14): day(), decode_line(), decode_terms(), Discount, encode(), integer(), OrderDiscount, period() (+6 more)

### Community 46 - "Community 46"
Cohesion: 0.17
Nodes (21): apply_card(), card_state(), _card_state(), CardConsent, check_card(), _check_recipient(), Consent, consented_phones() (+13 more)

### Community 47 - "Community 47"
Cohesion: 0.12
Nodes (25): accounts, app_meta, backup_runs, backup_runs_time, settings, backup_runs_time, partners, partners_no_delete (+17 more)

### Community 49 - "Community 49"
Cohesion: 0.14
Nodes (19): _document(), export_pdf(), export_xlsx(), band(), put(), text_height(), _footer_html(), _header_html() (+11 more)

### Community 50 - "Community 50"
Cohesion: 0.15
Nodes (16): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+8 more)

### Community 51 - "Community 51"
Cohesion: 0.12
Nodes (4): BackupTab, RestoreConfirmDialog, SecretDialog, ShowKeyDialog

### Community 52 - "Community 52"
Cohesion: 0.12
Nodes (14): _cannot_open(), main(), do_logout(), do_restore(), _scheduled(), _scheduled_done(), show_login(), _mark() (+6 more)

### Community 53 - "Community 53"
Cohesion: 0.23
Nodes (24): RfqError, _append_request(), cancel_request(), _current(), get_quote(), get_request(), _hash(), invited_responses() (+16 more)

### Community 54 - "Community 54"
Cohesion: 0.13
Nodes (16): build_plan(), compare_offers(), Issue, line_issues(), Need, _need_map(), Offer, offer_issues() (+8 more)

### Community 55 - "Community 55"
Cohesion: 0.15
Nodes (16): chat_url(), normalize_phone(), configured_message(), confirmed_phone(), parse_reminder_offsets(), preview_fields(), preview_template(), require_enabled() (+8 more)

### Community 56 - "Community 56"
Cohesion: 0.13
Nodes (13): account_choices(), _cell(), _csv_head(), _csv_row(), journal(), _journal_count(), journal_csv(), _journal_groups() (+5 more)

### Community 57 - "Community 57"
Cohesion: 0.10
Nodes (11): balance(), confirm(), context(), enabled(), prepare(), _basket(), convert(), Converted (+3 more)

### Community 58 - "Community 58"
Cohesion: 0.17
Nodes (16): check(), clean(), _clean_identity(), _clean_print(), load(), put(), _put_fields(), save() (+8 more)

### Community 61 - "Community 61"
Cohesion: 0.10
Nodes (6): _AttachmentWhatsAppPreview, open_statement_whatsapp(), sale_attachment(), SaleWhatsAppPreview, _save_pdf(), StatementWhatsAppPreview

### Community 62 - "Community 62"
Cohesion: 0.12
Nodes (4): HistoryRecord, SupplierDocumentsDialog, RfqPage, save()

### Community 63 - "Community 63"
Cohesion: 0.21
Nodes (14): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+6 more)

### Community 64 - "Community 64"
Cohesion: 0.14
Nodes (10): add_table(), details(), is_atomic_value(), metrics(), note(), records(), section(), _summary_cell_text() (+2 more)

### Community 65 - "Community 65"
Cohesion: 0.16
Nodes (12): is_current(), _layer(), _nonneg(), nrv_unit(), NrvError, Restore, restore_on_return(), return_parts() (+4 more)

### Community 66 - "Community 66"
Cohesion: 0.14
Nodes (13): collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract(), invoices_without_contract() (+5 more)

### Community 67 - "Community 67"
Cohesion: 0.09
Nodes (5): DocumentEditor, PurchaseReturnEditor, QuantityEditor, ReceiveEditor, ReturnEditor

### Community 68 - "Community 68"
Cohesion: 0.20
Nodes (12): _check_backing(), DepositError, _digest(), history(), _key(), _lines(), _post(), post_document() (+4 more)

### Community 69 - "Community 69"
Cohesion: 0.15
Nodes (18): audit_log, audit_log_time, backup_runs_new, user_permissions, users, journal_entries_period_locked, period_locks, period_locks_no_delete (+10 more)

### Community 70 - "Community 70"
Cohesion: 0.18
Nodes (10): _apply_pragmas(), db_path(), _is_empty(), NestedTransaction, open_db(), open_reader(), read_app_id(), read_snapshot() (+2 more)

### Community 71 - "Community 71"
Cohesion: 0.11
Nodes (10): ask(), chip(), confirm_discard_invoice(), form(), kbd(), kpi_tile(), muted(), muted_icon() (+2 more)

### Community 72 - "Community 72"
Cohesion: 0.14
Nodes (5): AppearanceTab, AuditTab, SettingsPage, ShortcutsTab, _table()

### Community 73 - "Community 73"
Cohesion: 0.13
Nodes (5): dispose(), _Receiver, run_async(), wait_all(), _Worker

### Community 74 - "Community 74"
Cohesion: 0.17
Nodes (5): fmt(), _combo(), QuoteDialog, combo(), term_fields()

### Community 75 - "Community 75"
Cohesion: 0.18
Nodes (11): collect_payment(), ContractError, Guarantor, _hash(), _payment_hash(), post_contract(), PostedContract, PostedPayment (+3 more)

### Community 76 - "Community 76"
Cohesion: 0.20
Nodes (11): blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period(), Locked, LockError, _require() (+3 more)

### Community 77 - "Community 77"
Cohesion: 0.16
Nodes (14): _open_request(), prepare_rfq_preview(), prepare_sale_preview(), prepare_statement_preview(), rfq_recipients(), RfqPreview, RfqRecipients, sale_recipient() (+6 more)

### Community 80 - "Community 80"
Cohesion: 0.20
Nodes (7): cleanup_abandoned_pdfs(), _preview_folder(), _private_directory(), _reparse(), _staging_root(), temporary_pdf(), svg_file()

### Community 81 - "Community 81"
Cohesion: 0.16
Nodes (8): compute(), customer_figures(), financing_base(), _half_up(), InterestTax, InterestTaxError, split_monthly(), quote()

### Community 82 - "Community 82"
Cohesion: 0.20
Nodes (16): inventory_writedown_lines, inventory_writedown_lines_layer, inventory_writedown_lines_no_delete, inventory_writedown_lines_no_update, inventory_writedowns, inventory_writedowns_final, inventory_writedowns_identity, inventory_writedowns_new_valuation (+8 more)

### Community 83 - "Community 83"
Cohesion: 0.16
Nodes (12): approve(), AwardSaved, _basket_snapshot(), cancel_award(), _effective(), get_awards(), _last_award(), load_inputs() (+4 more)

### Community 84 - "Community 84"
Cohesion: 0.22
Nodes (9): cancel_count(), count_safe(), Counted, days_since_count(), _digest(), gap(), latest_count(), _lines() (+1 more)

### Community 85 - "Community 85"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 86 - "Community 86"
Cohesion: 0.21
Nodes (9): _check(), installment_tax_active(), last_change(), load(), needs_confirmation(), save(), _stored(), TaxSettings (+1 more)

### Community 87 - "Community 87"
Cohesion: 0.21
Nodes (13): _authorized_ids(), _day(), _eligible_ids(), _enabled_config(), prepare_reminder_preview(), _recipient(), reminder_count(), reminder_list_view() (+5 more)

### Community 89 - "Community 89"
Cohesion: 0.11
Nodes (7): action_row(), activate_button(), danger_button(), deferred_button(), InvoiceTotal, menu_button(), primary_button()

### Community 90 - "Community 90"
Cohesion: 0.21
Nodes (3): alert_notice(), alert_text(), AlertCenter

### Community 92 - "Community 92"
Cohesion: 0.21
Nodes (15): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+7 more)

### Community 93 - "Community 93"
Cohesion: 0.24
Nodes (8): _closed_month_end(), evaluate(), _has_generation(), PostedRecognition, recognise_in_tx(), recognise_month(), RecognitionError, _schedule_hash()

### Community 94 - "Community 94"
Cohesion: 0.13
Nodes (3): _button(), SessionPanel, StatusLed

### Community 95 - "Community 95"
Cohesion: 0.19
Nodes (7): allocate(), MoneyError, parse_money(), percent_of(), to_latin(), norm_ar(), scanner_fix()

### Community 96 - "Community 96"
Cohesion: 0.17
Nodes (6): size_search_key(), mobile(), national_id(), suggest_item_code(), tire_size(), ValidationError

### Community 97 - "Community 97"
Cohesion: 0.20
Nodes (14): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, item_attrs, item_attrs_key_value, item_fields, items, items_kind (+6 more)

### Community 98 - "Community 98"
Cohesion: 0.20
Nodes (7): allowed_prices(), base_prices(), effective(), get(), LotPriceError, set_prices(), tier_price()

### Community 104 - "Community 104"
Cohesion: 0.13
Nodes (3): _HistoryModel, ReportModel, TupleModel

### Community 105 - "Community 105"
Cohesion: 0.18
Nodes (3): OpeningTab, ReverseOpeningDialog, Notice

### Community 106 - "Community 106"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 107 - "Community 107"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 108 - "Community 108"
Cohesion: 0.27
Nodes (11): _discard(), _fsync(), _fsync_dir(), _has_users(), _keep_damaged(), _protect_restored_consents(), restore_file(), _settle_live_db() (+3 more)

### Community 109 - "Community 109"
Cohesion: 0.22
Nodes (8): account_balance(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry(), unbalanced_entries(), valid_date()

### Community 116 - "Community 116"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 117 - "Community 117"
Cohesion: 0.17
Nodes (6): disposal_lines(), history(), _like(), origin(), rows(), totals()

### Community 118 - "Community 118"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 123 - "Community 123"
Cohesion: 0.26
Nodes (6): cumulative(), limits(), replay(), Segment, segments(), unit_values()

### Community 124 - "Community 124"
Cohesion: 0.20
Nodes (4): parse_percent(), reserve_for(), ShareError, split()

### Community 125 - "Community 125"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 126 - "Community 126"
Cohesion: 0.23
Nodes (4): PostedReversal, ReversalError, reverse(), reversible()

### Community 127 - "Community 127"
Cohesion: 0.26
Nodes (7): _count(), export_template(), ImportedQuote, _money(), read_quote(), _require(), _text()

### Community 128 - "Community 128"
Cohesion: 0.27
Nodes (6): can_see_purchases(), history(), ItemReference, _point(), PricePoint, references()

### Community 129 - "Community 129"
Cohesion: 0.26
Nodes (7): account_names(), balances(), count(), EntryView, get_entry(), movements(), _where()

### Community 131 - "Community 131"
Cohesion: 0.18
Nodes (3): CustomerDocumentsDialog, ReverseDepositDialog, ReverseReceiptDialog

### Community 134 - "Community 134"
Cohesion: 0.20
Nodes (3): TempPasswordDialog, ltr_edit(), PasswordEdit

### Community 136 - "Community 136"
Cohesion: 0.29
Nodes (5): _int(), purchase_line_split(), resolve_rate(), split_inclusive(), tax_on_exclusive()

### Community 137 - "Community 137"
Cohesion: 0.31
Nodes (9): defective_disposal_lines, defective_disposal_lines_immutable, defective_disposal_lines_no_delete, defective_disposal_lines_range, defective_disposal_lines_segment, defective_disposals, defective_disposals_immutable, defective_disposals_no_delete (+1 more)

### Community 138 - "Community 138"
Cohesion: 0.25
Nodes (4): apply(), BackfillError, Plan, plan()

### Community 139 - "Community 139"
Cohesion: 0.25
Nodes (5): load(), reminder_context(), reminder_phone(), require_communication(), save()

### Community 145 - "Community 145"
Cohesion: 0.29
Nodes (5): Statement, statement(), StatementRow, summarize(), unassigned()

### Community 146 - "Community 146"
Cohesion: 0.20
Nodes (10): supplier_quote_lines, supplier_quote_lines_append_open, supplier_quote_lines_item, supplier_quote_lines_no_delete, supplier_quote_lines_no_update, supplier_quote_line_snapshot_consistent, supplier_quote_lines_append_open, supplier_quote_lines_no_delete (+2 more)

### Community 147 - "Community 147"
Cohesion: 0.29
Nodes (9): purchase_rfq_links, purchase_rfq_links_award, purchase_rfq_links_no_delete, purchase_rfq_links_no_update, purchase_rfq_links_valid, rfq_award_cancellations_not_received, rfq_awards_one_effective, rfq_revisions_blocked_by_award (+1 more)

### Community 148 - "Community 148"
Cohesion: 0.20
Nodes (4): _ContainsCompleter, search_completer(), searchable_edit(), trail_icon()

### Community 155 - "Community 155"
Cohesion: 0.33
Nodes (5): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units()

### Community 167 - "Community 167"
Cohesion: 0.36
Nodes (5): field(), Field, field_label(), kv_row(), ro_field()

### Community 168 - "Community 168"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 169 - "Community 169"
Cohesion: 0.32
Nodes (3): acquire(), release_all(), _try_lock()

### Community 170 - "Community 170"
Cohesion: 0.50
Nodes (5): backups_dir(), data_dir(), db_path(), logs_dir(), looks_synced_or_network()

### Community 171 - "Community 171"
Cohesion: 0.32
Nodes (3): get_invoice(), InvoiceLine, InvoiceView

### Community 172 - "Community 172"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 179 - "Community 179"
Cohesion: 0.43
Nodes (3): events(), reconcile(), record_in_tx()

### Community 180 - "Community 180"
Cohesion: 0.38
Nodes (3): _like(), lots(), summary()

### Community 184 - "Community 184"
Cohesion: 0.47
Nodes (3): DotError, mfg_key(), parse_dot()

### Community 185 - "Community 185"
Cohesion: 0.60
Nodes (5): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date

### Community 189 - "Community 189"
Cohesion: 0.70
Nodes (4): safe_counts, safe_counts_no_delete, safe_counts_no_update, safe_counts_one_per_date

## Knowledge Gaps
- **103 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `ReportsPage` connect `Community 34` to `Community 33`, `Community 7`, `Community 78`, `Community 21`, `Community 88`?**
  _High betweenness centrality (0.054) - this node is a cross-community bridge._
- **Are the 3 inferred relationships involving `Modal` (e.g. with `Notice` and `RfqPage`) actually correct?**
  _`Modal` has 3 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.0629746835443038 - nodes in this community are weakly interconnected._
- **Why does `WorkspaceEditor` connect `Community 1` to `Community 35`, `Community 45`, `Community 143`, `Community 112`, `Community 114`, `Community 53`, `Community 54`, `Community 88`, `Community 95`?**
  _High betweenness centrality (0.043) - this node is a cross-community bridge._
- **Are the 14 inferred relationships involving `PosPage` (e.g. with `MoneyError` and `SaleError`) actually correct?**
  _`PosPage` has 14 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.058738738738738736 - nodes in this community are weakly interconnected._
- **Why does `ListPage` connect `Community 78` to `Community 34`, `Community 5`, `Community 133`, `Community 7`, `Community 104`, `Community 8`, `Community 10`, `Community 12`, `Community 14`, `Community 110`, `Community 142`, `Community 79`, `Community 115`, `Community 183`, `Community 153`, `Community 62`, `Community 159`?**
  _High betweenness centrality (0.037) - this node is a cross-community bridge._