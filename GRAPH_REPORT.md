# Graph Report - morv  (2026-12-05)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 4962 nodes · 10888 edges · 291 communities (150 shown, 141 thin omitted)
- Extraction: 93% EXTRACTED · 7% INFERRED · 0% AMBIGUOUS · INFERRED: 728 edges (avg confidence: 0.93)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `fecfd650`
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
- Community 120
- Community 121
- Community 122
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
- Community 181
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
- Community 196
- Community 197
- Community 198
- Community 199
- Community 200
- Community 201
- Community 202
- Community 203
- Community 204
- Community 205
- Community 206
- Community 207
- Community 209
- Community 210
- Community 211
- Community 212
- Community 213
- Community 214
- Community 215
- Community 216
- Community 217
- Community 218
- Community 219
- Community 220
- Community 221
- Community 222
- Community 223
- Community 224
- Community 225
- Community 226
- Community 227
- Community 228
- Community 229
- Community 230
- Community 231
- Community 232
- Community 233
- Community 234
- Community 235
- Community 236
- Community 237
- Community 238
- Community 239
- Community 240
- Community 241
- Community 242
- Community 243
- Community 244
- Community 245
- Community 246
- Community 247
- Community 248
- Community 249
- Community 250
- Community 251
- Community 252
- Community 253
- Community 254
- Community 255
- Community 257
- Community 259

## God Nodes (most connected - your core abstractions)
1. `WhatsAppError` - 95 edges
2. `Modal` - 82 edges
3. `PosPage` - 80 edges
4. `RfqError` - 70 edges
5. `WorkspaceEditor` - 58 edges
6. `RfqPage` - 57 edges
7. `ListPage` - 57 edges
8. `users` - 55 edges
9. `Table` - 53 edges
10. `MainWindow` - 51 edges

## Surprising Connections (you probably didn't know these)
- `can_preview_statement()` --uses--> `WhatsAppError`  [INFERRED]
  ui/whatsapp_documents.py → core/whatsapp.py
- `handoff()` --uses--> `WhatsAppError`  [INFERRED]
  ui/whatsapp_history.py → core/whatsapp.py
- `last_reminder_text()` --uses--> `WhatsAppError`  [INFERRED]
  ui/whatsapp_history.py → core/whatsapp.py
- `read_terms()` --uses--> `Discount`  [INFERRED]
  ui/rfq_fields.py → core/rfq.py
- `context()` --uses--> `RfqError`  [INFERRED]
  infra/rfq_identity.py → core/rfq.py

## Import Cycles
- None detected.

## Communities (291 total, 141 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.06
Nodes (49): _band(), body_html(), _contact_bar(), content_px(), Document, document_html(), footer_html(), _gap() (+41 more)

### Community 1 - "Community 1"
Cohesion: 0.07
Nodes (44): account_statement(), balance_sheet(), _balance_to(), bank_reconciliations(), _bp_text(), build(), build_for(), cash_count_history() (+36 more)

### Community 2 - "Community 2"
Cohesion: 0.06
Nodes (37): _check_backing(), DepositError, _digest(), history(), _key(), _lines(), _post(), post_document() (+29 more)

### Community 3 - "Community 3"
Cohesion: 0.06
Nodes (5): InvoiceLineTable, _amount_or_percent_row(), PurchaseForm, PurchasesPage, _resolve_amount_or_percent()

### Community 4 - "Community 4"
Cohesion: 0.05
Nodes (60): cost_layers, cost_layers_fixed, cost_layers_no_delete, cost_layers_open, stock_lots, stock_lots_fixed, stock_lots_item, stock_lots_no_delete (+52 more)

### Community 5 - "Community 5"
Cohesion: 0.05
Nodes (22): blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period(), Locked, LockError, _require() (+14 more)

### Community 6 - "Community 6"
Cohesion: 0.05
Nodes (18): _clean(), create(), delete(), _duplicate(), get(), has_documents(), Supplier, SupplierError (+10 more)

### Community 8 - "Community 8"
Cohesion: 0.07
Nodes (24): _defective_value(), _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total() (+16 more)

### Community 9 - "Community 9"
Cohesion: 0.07
Nodes (29): calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end(), _next_month() (+21 more)

### Community 10 - "Community 10"
Cohesion: 0.07
Nodes (49): items, cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, journal_entries, journal_entries_no_delete (+41 more)

### Community 11 - "Community 11"
Cohesion: 0.08
Nodes (19): _check_installment_vat(), _defective_sale_parts(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _open_request(), _Part, _payload_hash() (+11 more)

### Community 12 - "Community 12"
Cohesion: 0.07
Nodes (19): size_search_key(), mobile(), national_id(), suggest_item_code(), tire_size(), ValidationError, detail_text(), entity_label() (+11 more)

### Community 13 - "Community 13"
Cohesion: 0.09
Nodes (26): AdjustLine, _digest(), _entry_lines(), _gain_cost(), _gain_writedown(), history(), link_gains(), _new_header() (+18 more)

### Community 14 - "Community 14"
Cohesion: 0.07
Nodes (12): _AttachmentWhatsAppPreview, can_preview_statement(), open_receipt_whatsapp(), open_return_whatsapp(), open_statement_whatsapp(), ReceiptWhatsAppPreview, return_table(), ReturnWhatsAppPreview (+4 more)

### Community 15 - "Community 15"
Cohesion: 0.09
Nodes (25): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+17 more)

### Community 16 - "Community 16"
Cohesion: 0.09
Nodes (44): rfq_requests, rfq_requests_no_delete, rfq_requests_pointer_only, comparison_cycles, comparison_cycles_has_inputs, comparison_cycles_new_open, comparison_cycles_no_delete, comparison_cycles_seal_only (+36 more)

### Community 17 - "Community 17"
Cohesion: 0.10
Nodes (24): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), opening_of() (+16 more)

### Community 18 - "Community 18"
Cohesion: 0.12
Nodes (31): _active_managers(), audit(), audit_rows(), AuthError, change_own_password(), check_new_user(), _check_username(), configured_permission_limit() (+23 more)

### Community 20 - "Community 20"
Cohesion: 0.07
Nodes (10): ask(), Confirm, _ContentFitFilter, info(), Message, Modal, SectionedFormModal, ReverseOpeningDialog (+2 more)

### Community 21 - "Community 21"
Cohesion: 0.09
Nodes (5): _cell_text(), ReportsPage, publish(), done(), _Rows

### Community 22 - "Community 22"
Cohesion: 0.08
Nodes (3): opener_button(), ChartPoint, placeholder()

### Community 23 - "Community 23"
Cohesion: 0.12
Nodes (26): authorize(), classify(), _common(), DefectiveError, _digest(), Disposal, has_later(), impair() (+18 more)

### Community 24 - "Community 24"
Cohesion: 0.12
Nodes (33): BackupError, BackupInfo, BackupResult, change_backup_password(), _checked_device_dek(), copy_to_usb(), create_backup(), device_dek() (+25 more)

### Community 25 - "Community 25"
Cohesion: 0.09
Nodes (37): customers, suppliers, whatsapp_consents, whatsapp_customer_consent_active, whatsapp_customer_consent_history, whatsapp_customer_consent_invalidate, whatsapp_supplier_consent_active, whatsapp_supplier_consent_history (+29 more)

### Community 26 - "Community 26"
Cohesion: 0.13
Nodes (31): _apply(), approve(), cancel(), _check_history(), _close(), _close_requests(), _commercial_gate(), _day() (+23 more)

### Community 27 - "Community 27"
Cohesion: 0.07
Nodes (7): _count(), export_template(), ImportedQuote, _money(), read_quote(), _require(), _text()

### Community 28 - "Community 28"
Cohesion: 0.09
Nodes (24): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units(), available_lots(), book_value(), check_picks() (+16 more)

### Community 29 - "Community 29"
Cohesion: 0.09
Nodes (4): DashboardPage, on_done(), kpi_destination(), LineChart

### Community 30 - "Community 30"
Cohesion: 0.09
Nodes (38): rfq_invites, rfq_invites_append_open, rfq_invites_no_delete, rfq_invites_no_update, rfq_invites_supplier, rfq_lines, rfq_lines_append_open, rfq_lines_item (+30 more)

### Community 32 - "Community 32"
Cohesion: 0.12
Nodes (22): _b64(), _check_ring(), _derive(), fingerprint(), _hash_file(), matches(), new_keyring(), _open_body() (+14 more)

### Community 33 - "Community 33"
Cohesion: 0.11
Nodes (21): chat_url(), normalize_phone(), configured_message(), confirmed_phone(), parse_reminder_offsets(), preview_fields(), preview_template(), require_enabled() (+13 more)

### Community 34 - "Community 34"
Cohesion: 0.08
Nodes (35): rfq_award_balances, rfq_award_cancellations, rfq_award_cancellations_line, rfq_award_cancellations_no_delete, rfq_award_cancellations_no_update, rfq_award_cancellations_valid, rfq_award_lines, rfq_award_lines_no_delete (+27 more)

### Community 35 - "Community 35"
Cohesion: 0.12
Nodes (24): post_invoice_with_payment(), PostedPurchase, _allocate_freight(), _check_items(), _Checked, compute_allocations(), compute_line_taxes(), last_cost() (+16 more)

### Community 36 - "Community 36"
Cohesion: 0.06
Nodes (8): DocumentEditor, PurchaseReturnEditor, QuantityEditor, DecisionEditor, ChoiceQuantityEditor, MatchEditor, ReceiveEditor, ReturnEditor

### Community 38 - "Community 38"
Cohesion: 0.12
Nodes (15): cancel(), _digest(), drifted(), gaps(), history(), _key(), latest(), program_balance() (+7 more)

### Community 40 - "Community 40"
Cohesion: 0.09
Nodes (10): ButtonHighlight, ControlFeedback, install(), apply(), available_fonts(), colors(), load_bundled_fonts(), palette() (+2 more)

### Community 41 - "Community 41"
Cohesion: 0.11
Nodes (26): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+18 more)

### Community 42 - "Community 42"
Cohesion: 0.15
Nodes (14): day(), decode_line(), decode_terms(), Discount, encode(), integer(), OrderDiscount, period() (+6 more)

### Community 43 - "Community 43"
Cohesion: 0.17
Nodes (21): apply_card(), card_state(), _card_state(), CardConsent, check_card(), _check_recipient(), Consent, consented_phones() (+13 more)

### Community 45 - "Community 45"
Cohesion: 0.11
Nodes (15): _cannot_open(), main(), do_logout(), do_restore(), _scheduled(), _scheduled_done(), show_login(), _mark() (+7 more)

### Community 46 - "Community 46"
Cohesion: 0.21
Nodes (26): RfqError, _append_request(), cancel_request(), _current(), get_quote(), get_request(), _hash(), _incoming_revision_requires_reason() (+18 more)

### Community 47 - "Community 47"
Cohesion: 0.10
Nodes (6): AdaptiveCards, FormBody, HeaderPlacement, PageFrame, scroll_content(), TaxTab

### Community 49 - "Community 49"
Cohesion: 0.14
Nodes (19): _document(), export_pdf(), export_xlsx(), band(), put(), text_height(), _footer_html(), _header_html() (+11 more)

### Community 50 - "Community 50"
Cohesion: 0.17
Nodes (18): add_custom_field(), all_fields(), by_barcode(), _clean(), create(), delete(), Field, fields() (+10 more)

### Community 51 - "Community 51"
Cohesion: 0.12
Nodes (3): price_basket(), CompareDialog, CompareModel

### Community 53 - "Community 53"
Cohesion: 0.11
Nodes (13): _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek(), save_dek(), get_awards(), get_offer() (+5 more)

### Community 54 - "Community 54"
Cohesion: 0.13
Nodes (17): build_plan(), _check_capacities(), compare_offers(), Issue, line_issues(), Need, _need_map(), Offer (+9 more)

### Community 55 - "Community 55"
Cohesion: 0.09
Nodes (3): open_main_db(), _pre_migration_backup(), BasketPrice

### Community 56 - "Community 56"
Cohesion: 0.14
Nodes (24): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_purchase_return, cost_allocations_return, purchase_return_lines (+16 more)

### Community 57 - "Community 57"
Cohesion: 0.13
Nodes (13): export_for(), journal(), _journal_count(), journal_csv(), journal_csv_for(), _journal_groups(), _publish(), cleanup_abandoned_pdfs() (+5 more)

### Community 58 - "Community 58"
Cohesion: 0.17
Nodes (16): check(), clean(), _clean_identity(), _clean_print(), load(), put(), _put_fields(), save() (+8 more)

### Community 61 - "Community 61"
Cohesion: 0.14
Nodes (24): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+16 more)

### Community 62 - "Community 62"
Cohesion: 0.15
Nodes (3): BackupTab, SecretDialog, ShowKeyDialog

### Community 63 - "Community 63"
Cohesion: 0.12
Nodes (19): app_meta, backup_runs, backup_runs_time, settings, audit_log, audit_log_time, backup_runs_new, backup_runs_time (+11 more)

### Community 64 - "Community 64"
Cohesion: 0.21
Nodes (14): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+6 more)

### Community 65 - "Community 65"
Cohesion: 0.13
Nodes (13): balance(), confirm(), context(), enabled(), prepare(), _basket(), _check_due_basis(), convert() (+5 more)

### Community 66 - "Community 66"
Cohesion: 0.16
Nodes (14): _check_customer(), _check_items(), _check_pricing(), compute_sale_totals(), _for_sale_line(), next_number_preview(), _payload_hash(), post_sale() (+6 more)

### Community 67 - "Community 67"
Cohesion: 0.13
Nodes (4): AppearanceTab, AuditTab, ShortcutsTab, _table()

### Community 68 - "Community 68"
Cohesion: 0.16
Nodes (12): is_current(), _layer(), _nonneg(), nrv_unit(), NrvError, Restore, restore_on_return(), return_parts() (+4 more)

### Community 69 - "Community 69"
Cohesion: 0.14
Nodes (13): collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract(), invoices_without_contract() (+5 more)

### Community 70 - "Community 70"
Cohesion: 0.23
Nodes (20): _calculation(), _customer(), _day(), _effective_state(), get_quote(), history(), _integer(), _json() (+12 more)

### Community 72 - "Community 72"
Cohesion: 0.16
Nodes (3): PartyPopup, PartySearch, phone_query()

### Community 73 - "Community 73"
Cohesion: 0.11
Nodes (7): parse_percent(), reserve_for(), ShareError, split(), _like(), lots(), summary()

### Community 74 - "Community 74"
Cohesion: 0.10
Nodes (6): BackupStatus, snapshot(), show_offer_terms(), combo(), read_terms(), term_fields()

### Community 75 - "Community 75"
Cohesion: 0.14
Nodes (9): _balance(), _band(), dot_lots(), reorder_rows(), turnover(), net_value(), Turnover, variance_ledger() (+1 more)

### Community 76 - "Community 76"
Cohesion: 0.16
Nodes (4): ClassifyDialog, _SegmentForm, SupplierReturnDialog, ValueDialog

### Community 78 - "Community 78"
Cohesion: 0.18
Nodes (4): Customer, CustomerDialog, CustomersPage, VehicleDialog

### Community 79 - "Community 79"
Cohesion: 0.18
Nodes (10): _apply_pragmas(), db_path(), _is_empty(), NestedTransaction, open_db(), open_reader(), read_app_id(), read_snapshot() (+2 more)

### Community 80 - "Community 80"
Cohesion: 0.19
Nodes (14): _account_ok(), close_and_hand_over(), _digest(), _key(), _post_locked(), post_movement(), post_supplier_payment_in_transaction(), post_vat_movement() (+6 more)

### Community 81 - "Community 81"
Cohesion: 0.13
Nodes (3): DepositDialog, ReceiptDialog, DateEdit

### Community 83 - "Community 83"
Cohesion: 0.13
Nodes (5): import_needs(), _Receiver, run_async(), wait_all(), _Worker

### Community 84 - "Community 84"
Cohesion: 0.19
Nodes (12): _clean(), create(), CustomerError, delete(), _duplicate(), _from_row(), get(), has_documents() (+4 more)

### Community 85 - "Community 85"
Cohesion: 0.18
Nodes (11): collect_payment(), ContractError, Guarantor, _hash(), _payment_hash(), post_contract(), PostedContract, PostedPayment (+3 more)

### Community 86 - "Community 86"
Cohesion: 0.13
Nodes (11): ask(), chip(), confirm_discard_invoice(), field_label(), form(), kbd(), kpi_tile(), kv_row() (+3 more)

### Community 88 - "Community 88"
Cohesion: 0.16
Nodes (14): _open_request(), prepare_rfq_preview(), prepare_sale_preview(), prepare_statement_preview(), rfq_recipients(), RfqPreview, RfqRecipients, sale_recipient() (+6 more)

### Community 90 - "Community 90"
Cohesion: 0.16
Nodes (3): HistoryDialog, loaded(), _HistoryModel

### Community 92 - "Community 92"
Cohesion: 0.16
Nodes (8): compute(), customer_figures(), financing_base(), _half_up(), InterestTax, InterestTaxError, split_monthly(), quote()

### Community 93 - "Community 93"
Cohesion: 0.22
Nodes (16): accounts, partners, partners_no_delete, treasury_movements, treasury_movements_no_delete, treasury_movements_no_update, opening_balance_lines_new, treasury_movements_no_delete (+8 more)

### Community 94 - "Community 94"
Cohesion: 0.19
Nodes (16): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+8 more)

### Community 95 - "Community 95"
Cohesion: 0.20
Nodes (16): inventory_writedown_lines, inventory_writedown_lines_layer, inventory_writedown_lines_no_delete, inventory_writedown_lines_no_update, inventory_writedowns, inventory_writedowns_final, inventory_writedowns_identity, inventory_writedowns_new_valuation (+8 more)

### Community 96 - "Community 96"
Cohesion: 0.22
Nodes (8): _closed_month_end(), evaluate(), _has_generation(), PostedRecognition, recognise_in_tx(), recognise_month(), RecognitionError, _schedule_hash()

### Community 97 - "Community 97"
Cohesion: 0.17
Nodes (10): approve(), _arguments(), Comparison, load(), _load(), award_table(), _discount(), offer_table() (+2 more)

### Community 98 - "Community 98"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 99 - "Community 99"
Cohesion: 0.21
Nodes (13): _authorized_ids(), _day(), _eligible_ids(), _enabled_config(), prepare_reminder_preview(), _recipient(), reminder_count(), reminder_list_view() (+5 more)

### Community 102 - "Community 102"
Cohesion: 0.17
Nodes (10): _attempt(), begin(), can_view(), confirm(), Contact, finish(), _fresh(), history() (+2 more)

### Community 103 - "Community 103"
Cohesion: 0.15
Nodes (6): Fact, guidance(), Guidance, GuidedError, NeedsConfirmation, _short_cash()

### Community 104 - "Community 104"
Cohesion: 0.23
Nodes (9): _check(), installment_tax_active(), last_change(), load(), needs_confirmation(), save(), _stored(), TaxSettings (+1 more)

### Community 105 - "Community 105"
Cohesion: 0.19
Nodes (10): add_partner(), expense_accounts(), list_partners(), movement_info(), movement_vat_period(), Partner, partner_balance(), _sides() (+2 more)

### Community 106 - "Community 106"
Cohesion: 0.19
Nodes (5): confirm_warnings(), GuidanceDialog, _label(), refuse(), show_guidance()

### Community 107 - "Community 107"
Cohesion: 0.17
Nodes (3): CancelPlanDialog, OfferAwardsDialog, SavedDocumentsDialog

### Community 108 - "Community 108"
Cohesion: 0.13
Nodes (3): _button(), SessionPanel, StatusLed

### Community 109 - "Community 109"
Cohesion: 0.19
Nodes (7): allocate(), MoneyError, parse_money(), percent_of(), to_latin(), norm_ar(), scanner_fix()

### Community 110 - "Community 110"
Cohesion: 0.22
Nodes (8): build(), _cash_balance(), _effective_kinds(), _entries(), Flow, source_name(), Statement, table_rows()

### Community 111 - "Community 111"
Cohesion: 0.21
Nodes (13): defective_stock, defective_stock_frozen_columns, defective_stock_item, defective_stock_no_delete, defective_disposal_lines, defective_disposal_lines_immutable, defective_disposal_lines_no_delete, defective_disposal_lines_range (+5 more)

### Community 112 - "Community 112"
Cohesion: 0.20
Nodes (7): allowed_prices(), base_prices(), effective(), get(), LotPriceError, set_prices(), tier_price()

### Community 113 - "Community 113"
Cohesion: 0.18
Nodes (7): backups_dir(), data_dir(), db_path(), logs_dir(), looks_synced_or_network(), icon(), svg_file()

### Community 114 - "Community 114"
Cohesion: 0.28
Nodes (14): _authorize(), _document(), _identity(), prepare_return_preview(), _purchase_document(), _recipient(), return_recipient(), ReturnDocument (+6 more)

### Community 116 - "Community 116"
Cohesion: 0.25
Nodes (11): _discard(), _fsync(), _fsync_dir(), _has_users(), _keep_damaged(), _protect_restored_consents(), restore_file(), _settle_live_db() (+3 more)

### Community 117 - "Community 117"
Cohesion: 0.21
Nodes (8): _actual(), _bp(), build(), Doc, _expected(), Share, Statement, table_rows()

### Community 118 - "Community 118"
Cohesion: 0.17
Nodes (3): CustomerDocumentsDialog, ReverseDepositDialog, ReverseReceiptDialog

### Community 120 - "Community 120"
Cohesion: 0.20
Nodes (3): NewUserDialog, TempPasswordDialog, UsersTab

### Community 121 - "Community 121"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 122 - "Community 122"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 123 - "Community 123"
Cohesion: 0.22
Nodes (8): account_balance(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry(), unbalanced_entries(), valid_date()

### Community 124 - "Community 124"
Cohesion: 0.24
Nodes (9): approve(), AwardSaved, _basket_snapshot(), cancel_award(), _effective(), _last_award(), load_inputs(), _search_note() (+1 more)

### Community 133 - "Community 133"
Cohesion: 0.23
Nodes (7): cumulative(), limits(), replay(), Segment, segments(), unit_values(), ex_vat()

### Community 134 - "Community 134"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 135 - "Community 135"
Cohesion: 0.32
Nodes (8): applied(), _checksum(), current_version(), load_migrations(), migrate(), Migration, MigrationError, pending()

### Community 136 - "Community 136"
Cohesion: 0.17
Nodes (6): disposal_lines(), history(), _like(), origin(), rows(), totals()

### Community 137 - "Community 137"
Cohesion: 0.27
Nodes (9): _allowed_kinds(), _condition(), Hit, _parameters(), _pattern(), _query(), resolve(), search() (+1 more)

### Community 138 - "Community 138"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 139 - "Community 139"
Cohesion: 0.21
Nodes (6): held_lots(), _held_lots(), _joins(), live_oldest_dot(), lot_facts(), per_item()

### Community 140 - "Community 140"
Cohesion: 0.15
Nodes (7): action_row(), activate_button(), danger_button(), deferred_button(), icon_button(), menu_button(), primary_button()

### Community 146 - "Community 146"
Cohesion: 0.24
Nodes (5): age_weeks(), DotError, mfg_key(), parse_dot(), _week_start()

### Community 147 - "Community 147"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 148 - "Community 148"
Cohesion: 0.26
Nodes (5): _int(), purchase_line_split(), resolve_rate(), split_inclusive(), tax_on_exclusive()

### Community 149 - "Community 149"
Cohesion: 0.23
Nodes (4): PostedReversal, ReversalError, reverse(), reversible()

### Community 150 - "Community 150"
Cohesion: 0.27
Nodes (7): build(), sections(), Line, _rows(), Section, Statement, table_rows()

### Community 151 - "Community 151"
Cohesion: 0.32
Nodes (11): installment_return_adjustments, installment_return_adjustments_contract, installment_return_adjustments_no_delete, installment_return_adjustments_no_update, installment_return_allocations, installment_return_allocations_no_delete, installment_return_allocations_no_update, installment_return_allocations_row (+3 more)

### Community 152 - "Community 152"
Cohesion: 0.32
Nodes (11): sale_quote_events, sale_quote_events_current, sale_quote_events_no_delete, sale_quote_events_no_update, sale_quote_revisions, sale_quote_revisions_no_delete, sale_quote_revisions_no_update, sale_quote_revisions_sequence (+3 more)

### Community 155 - "Community 155"
Cohesion: 0.24
Nodes (4): _money(), _qty(), RepairDialog, _today_edit()

### Community 162 - "Community 162"
Cohesion: 0.24
Nodes (3): hash_password(), new_recovery_key(), verify_password()

### Community 163 - "Community 163"
Cohesion: 0.24
Nodes (10): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, customers_name_norm, item_attrs, item_attrs_key_value, item_fields, items_kind (+2 more)

### Community 164 - "Community 164"
Cohesion: 0.25
Nodes (4): apply(), BackfillError, Plan, plan()

### Community 165 - "Community 165"
Cohesion: 0.29
Nodes (6): can_see_purchases(), history(), ItemReference, _point(), PricePoint, references()

### Community 166 - "Community 166"
Cohesion: 0.35
Nodes (8): _authorize(), _document(), installment_receipts(), prepare_receipt_preview(), receipt_recipient(), ReceiptDocument, ReceiptPreview, ReceiptRecipient

### Community 175 - "Community 175"
Cohesion: 0.29
Nodes (5): Statement, statement(), StatementRow, summarize(), unassigned()

### Community 176 - "Community 176"
Cohesion: 0.29
Nodes (4): build(), Row, Statement, table_rows()

### Community 177 - "Community 177"
Cohesion: 0.22
Nodes (6): choose_lots(), selected(), edit_need(), apply(), show_feedback(), document_detail()

### Community 188 - "Community 188"
Cohesion: 0.28
Nodes (4): allocate(), check_payments(), Payment, SaleRuleError

### Community 189 - "Community 189"
Cohesion: 0.44
Nodes (8): active_interest_recognitions, interest_recognition_reversals, interest_recognition_reversals_no_delete, interest_recognition_reversals_no_update, interest_recognitions, interest_recognitions_no_delete, interest_recognitions_no_update, interest_recognitions_period

### Community 199 - "Community 199"
Cohesion: 0.29
Nodes (5): _cell(), _csv_head(), _csv_row(), _safe(), to_csv()

### Community 200 - "Community 200"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 201 - "Community 201"
Cohesion: 0.39
Nodes (7): purchase_rfq_links, purchase_rfq_links_award, purchase_rfq_links_no_delete, purchase_rfq_links_no_update, purchase_rfq_links_valid, rfq_awards_one_effective, purchase_rfq_links_valid

### Community 202 - "Community 202"
Cohesion: 0.32
Nodes (3): acquire(), release_all(), _try_lock()

### Community 203 - "Community 203"
Cohesion: 0.32
Nodes (3): get_invoice(), InvoiceLine, InvoiceView

### Community 204 - "Community 204"
Cohesion: 0.43
Nodes (3): SaleLineIn, SellDialog, post()

### Community 205 - "Community 205"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 213 - "Community 213"
Cohesion: 0.32
Nodes (5): ltr_edit(), search_completer(), searchable_edit(), _SubmitLineEdit, trail_icon()

### Community 214 - "Community 214"
Cohesion: 0.38
Nodes (3): hidden_columns(), leaks(), requires_cost()

### Community 215 - "Community 215"
Cohesion: 0.43
Nodes (3): events(), reconcile(), record_in_tx()

### Community 216 - "Community 216"
Cohesion: 0.38
Nodes (3): is_complete(), run_first_setup(), SetupError

### Community 225 - "Community 225"
Cohesion: 0.48
Nodes (3): field(), Field, ro_field()

### Community 228 - "Community 228"
Cohesion: 0.60
Nodes (5): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date

### Community 230 - "Community 230"
Cohesion: 0.40
Nodes (3): account_choices(), param_choices(), vat()

### Community 231 - "Community 231"
Cohesion: 0.40
Nodes (3): _validate_vat(), vat_position(), VatPosition

### Community 236 - "Community 236"
Cohesion: 0.40
Nodes (4): can_view_history(), handoff(), last_reminder_text(), open_history()

### Community 238 - "Community 238"
Cohesion: 0.70
Nodes (4): safe_counts, safe_counts_no_delete, safe_counts_no_update, safe_counts_one_per_date

### Community 239 - "Community 239"
Cohesion: 0.60
Nodes (4): journal_entries_period_locked, period_locks, period_locks_no_delete, period_locks_no_update

### Community 240 - "Community 240"
Cohesion: 0.70
Nodes (4): customer_deposits, customer_deposits_no_delete, customer_deposits_no_update, idx_customer_deposits_customer

## Knowledge Gaps
- **141 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Modal` connect `Community 20` to `Community 0`, `Community 257`, `Community 5`, `Community 6`, `Community 14`, `Community 153`, `Community 158`, `Community 38`, `Community 167`, `Community 168`, `Community 39`, `Community 174`, `Community 177`, `Community 180`, `Community 186`, `Community 190`, `Community 191`, `Community 192`, `Community 62`, `Community 198`, `Community 74`, `Community 76`, `Community 78`, `Community 81`, `Community 211`, `Community 212`, `Community 90`, `Community 247`, `Community 220`, `Community 221`, `Community 248`, `Community 106`, `Community 107`, `Community 118`, `Community 246`, `Community 120`, `Community 126`, `Community 251`, `Community 252`, `Community 125`, `Community 254`, `Community 255`?**
  _High betweenness centrality (0.056) - this node is a cross-community bridge._
- **Are the 89 inferred relationships involving `WhatsAppError` (e.g. with `main()` and `configured_message()`) actually correct?**
  _`WhatsAppError` has 89 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.060814687320711415 - nodes in this community are weakly interconnected._
- **Why does `ReportsPage` connect `Community 21` to `Community 81`, `Community 1`, `Community 82`, `Community 52`?**
  _High betweenness centrality (0.045) - this node is a cross-community bridge._
- **Are the 6 inferred relationships involving `Modal` (e.g. with `Notice` and `edit_need()`) actually correct?**
  _`Modal` has 6 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.06801093643198906 - nodes in this community are weakly interconnected._
- **Why does `WorkspaceEditor` connect `Community 31` to `Community 130`, `Community 258`, `Community 132`, `Community 7`, `Community 42`, `Community 171`, `Community 109`, `Community 46`, `Community 81`, `Community 115`, `Community 54`, `Community 184`?**
  _High betweenness centrality (0.040) - this node is a cross-community bridge._