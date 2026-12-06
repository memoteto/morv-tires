# Graph Report - morv  (2026-12-06)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 5387 nodes · 11891 edges · 301 communities (170 shown, 131 thin omitted)
- Extraction: 93% EXTRACTED · 7% INFERRED · 0% AMBIGUOUS · INFERRED: 817 edges (avg confidence: 0.93)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `8456f6ad`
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
- Community 117
- Community 118
- Community 119
- Community 120
- Community 121
- Community 122
- Community 123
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
- Community 194
- Community 195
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
- Community 208
- Community 209
- Community 210
- Community 211
- Community 212
- Community 213
- Community 214
- Community 215
- Community 216
- Community 217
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
- Community 256
- Community 258
- Community 260
- Community 261
- Community 262
- Community 263
- Community 265
- Community 267
- Community 268

## God Nodes (most connected - your core abstractions)
1. `WhatsAppError` - 98 edges
2. `Modal` - 86 edges
3. `PosPage` - 80 edges
4. `RfqError` - 73 edges
5. `Table` - 60 edges
6. `RfqPage` - 59 edges
7. `WorkspaceEditor` - 58 edges
8. `ListPage` - 58 edges
9. `users` - 56 edges
10. `DecisionDialog` - 54 edges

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

## Communities (301 total, 131 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.06
Nodes (50): _band(), body_html(), _contact_bar(), content_px(), Document, document_html(), footer_html(), _gap() (+42 more)

### Community 2 - "Community 2"
Cohesion: 0.05
Nodes (21): _check_installment_vat(), _defective_sale_parts(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _open_request(), _Part, _payload_hash() (+13 more)

### Community 3 - "Community 3"
Cohesion: 0.06
Nodes (37): _check_backing(), DepositError, _digest(), history(), _key(), _lines(), _post(), post_document() (+29 more)

### Community 4 - "Community 4"
Cohesion: 0.06
Nodes (4): FrozenDocumentTable, DecisionDialog, load(), DecisionMatrix

### Community 5 - "Community 5"
Cohesion: 0.06
Nodes (29): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+21 more)

### Community 6 - "Community 6"
Cohesion: 0.05
Nodes (8): CollectPage, ContractForm, ContractsPage, InstallmentsPage, _RowsWithKpis, InstallmentReceiptsDialog, ReminderWhatsAppPreview, _row_label()

### Community 8 - "Community 8"
Cohesion: 0.05
Nodes (22): blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period(), Locked, LockError, _require() (+14 more)

### Community 9 - "Community 9"
Cohesion: 0.06
Nodes (32): _allocate(), calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end() (+24 more)

### Community 10 - "Community 10"
Cohesion: 0.07
Nodes (52): items, cost_layers, purchase_lines, stock_lots, stock_lots_fixed, stock_lots_item, stock_lots_no_delete, cost_layers_item_matches_line (+44 more)

### Community 11 - "Community 11"
Cohesion: 0.07
Nodes (24): _defective_value(), _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total() (+16 more)

### Community 12 - "Community 12"
Cohesion: 0.06
Nodes (15): cumulative(), limits(), replay(), Segment, segments(), unit_values(), BasketPrice, financial_segments() (+7 more)

### Community 13 - "Community 13"
Cohesion: 0.07
Nodes (12): QuoteHistoryDialog, _destination(), _export(), _filename(), _identity(), open_document(), quote_document(), QuoteDocumentPreview (+4 more)

### Community 14 - "Community 14"
Cohesion: 0.06
Nodes (13): _AttachmentWhatsAppPreview, can_preview_statement(), open_receipt_whatsapp(), open_return_whatsapp(), open_statement_whatsapp(), ReceiptWhatsAppPreview, return_table(), ReturnWhatsAppPreview (+5 more)

### Community 15 - "Community 15"
Cohesion: 0.05
Nodes (13): DepositDialog, InterestRecognitionDialog, LotPriceDialog, ask(), Confirm, _ContentFitFilter, info(), Message (+5 more)

### Community 16 - "Community 16"
Cohesion: 0.08
Nodes (30): account_statement(), balance_sheet(), bank_reconciliations(), build(), cash_flow(), credit_aging(), daily_sales(), deposit_balances() (+22 more)

### Community 17 - "Community 17"
Cohesion: 0.07
Nodes (46): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_layers_fixed, cost_layers_no_delete, cost_layers_open (+38 more)

### Community 18 - "Community 18"
Cohesion: 0.07
Nodes (43): customers, customers_name_norm, suppliers, suppliers_name_norm, whatsapp_consents, whatsapp_customer_consent_active, whatsapp_customer_consent_history, whatsapp_customer_consent_invalidate (+35 more)

### Community 20 - "Community 20"
Cohesion: 0.09
Nodes (26): AdjustLine, _digest(), _entry_lines(), _gain_cost(), _gain_writedown(), history(), link_gains(), _new_header() (+18 more)

### Community 21 - "Community 21"
Cohesion: 0.10
Nodes (24): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), opening_of() (+16 more)

### Community 22 - "Community 22"
Cohesion: 0.12
Nodes (31): _active_managers(), audit(), audit_rows(), AuthError, change_own_password(), check_new_user(), _check_username(), configured_permission_limit() (+23 more)

### Community 23 - "Community 23"
Cohesion: 0.11
Nodes (27): _account_ok(), add_partner(), close_and_hand_over(), _digest(), expense_accounts(), _key(), list_partners(), movement_info() (+19 more)

### Community 24 - "Community 24"
Cohesion: 0.12
Nodes (26): authorize(), classify(), _common(), DefectiveError, _digest(), Disposal, has_later(), impair() (+18 more)

### Community 25 - "Community 25"
Cohesion: 0.09
Nodes (5): _cell_text(), ReportsPage, publish(), done(), _Rows

### Community 26 - "Community 26"
Cohesion: 0.08
Nodes (41): rfq_invites, rfq_invites_append_open, rfq_invites_no_delete, rfq_invites_no_update, rfq_invites_supplier, rfq_lines, rfq_lines_append_open, rfq_lines_item (+33 more)

### Community 27 - "Community 27"
Cohesion: 0.13
Nodes (31): _apply(), approve(), cancel(), _check_history(), _close(), _close_requests(), _commercial_gate(), _day() (+23 more)

### Community 28 - "Community 28"
Cohesion: 0.09
Nodes (4): DashboardPage, on_done(), kpi_destination(), LineChart

### Community 29 - "Community 29"
Cohesion: 0.13
Nodes (32): BackupInfo, BackupResult, change_backup_password(), _checked_device_dek(), copy_to_usb(), create_backup(), device_dek(), device_key_state() (+24 more)

### Community 30 - "Community 30"
Cohesion: 0.07
Nodes (6): award_table(), _discount(), offer_table(), request_table(), _terms(), _combo()

### Community 31 - "Community 31"
Cohesion: 0.05
Nodes (9): DocumentEditor, PurchaseReturnEditor, QuantityEditor, DecisionEditor, ChoiceQuantityEditor, MatchEditor, QuoteDraftEditor, ReceiveEditor (+1 more)

### Community 34 - "Community 34"
Cohesion: 0.12
Nodes (22): _b64(), _check_ring(), _derive(), fingerprint(), _hash_file(), matches(), new_keyring(), _open_body() (+14 more)

### Community 35 - "Community 35"
Cohesion: 0.07
Nodes (9): BackupStatus, snapshot(), is_complete(), run_first_setup(), SetupError, can_view_history(), handoff(), last_reminder_text() (+1 more)

### Community 36 - "Community 36"
Cohesion: 0.11
Nodes (36): comparison_cycles, comparison_cycles_has_inputs, comparison_cycles_new_open, comparison_cycles_no_delete, comparison_cycles_seal_only, comparison_match_availability_snapshot, comparison_match_valid, comparison_matches (+28 more)

### Community 38 - "Community 38"
Cohesion: 0.12
Nodes (15): cancel(), _digest(), drifted(), gaps(), history(), _key(), latest(), program_balance() (+7 more)

### Community 39 - "Community 39"
Cohesion: 0.09
Nodes (34): rfq_award_balances, rfq_award_cancellations, rfq_award_cancellations_line, rfq_award_cancellations_no_delete, rfq_award_cancellations_no_update, rfq_award_cancellations_valid, rfq_award_lines, rfq_award_lines_no_delete (+26 more)

### Community 40 - "Community 40"
Cohesion: 0.08
Nodes (7): _count(), export_template(), ImportedQuote, _money(), read_quote(), _require(), _text()

### Community 41 - "Community 41"
Cohesion: 0.12
Nodes (21): chat_url(), normalize_phone(), configured_message(), confirmed_phone(), parse_reminder_offsets(), preview_fields(), preview_template(), require_enabled() (+13 more)

### Community 42 - "Community 42"
Cohesion: 0.09
Nodes (6): NewUserDialog, RestoreConfirmDialog, ShowKeyDialog, TempPasswordDialog, UsersTab, PasswordEdit

### Community 43 - "Community 43"
Cohesion: 0.09
Nodes (10): ButtonHighlight, ControlFeedback, install(), apply(), available_fonts(), colors(), load_bundled_fonts(), palette() (+2 more)

### Community 45 - "Community 45"
Cohesion: 0.14
Nodes (21): post_invoice_with_payment(), PostedPurchase, _allocate_freight(), _check_items(), _Checked, compute_allocations(), compute_line_taxes(), last_cost() (+13 more)

### Community 47 - "Community 47"
Cohesion: 0.14
Nodes (14): day(), decode_line(), decode_terms(), Discount, encode(), integer(), OrderDiscount, period() (+6 more)

### Community 48 - "Community 48"
Cohesion: 0.12
Nodes (19): available_lots(), book_value(), check_picks(), _check_picks(), consume_layer(), consumption_lines(), has_column(), has_release() (+11 more)

### Community 49 - "Community 49"
Cohesion: 0.09
Nodes (15): ask(), chip(), confirm_discard_invoice(), _ContainsCompleter, form(), kbd(), kpi_tile(), ltr_edit() (+7 more)

### Community 50 - "Community 50"
Cohesion: 0.17
Nodes (21): apply_card(), card_state(), _card_state(), CardConsent, check_card(), _check_recipient(), Consent, consented_phones() (+13 more)

### Community 51 - "Community 51"
Cohesion: 0.21
Nodes (26): RfqError, _append_request(), cancel_request(), _current(), get_quote(), get_request(), _hash(), _incoming_revision_requires_reason() (+18 more)

### Community 53 - "Community 53"
Cohesion: 0.11
Nodes (16): _cannot_open(), main(), do_logout(), do_restore(), _scheduled(), _scheduled_done(), show_login(), _mark() (+8 more)

### Community 54 - "Community 54"
Cohesion: 0.14
Nodes (19): _document(), export_pdf(), export_xlsx(), band(), put(), text_height(), _footer_html(), _header_html() (+11 more)

### Community 55 - "Community 55"
Cohesion: 0.17
Nodes (18): add_custom_field(), all_fields(), by_barcode(), _clean(), create(), delete(), Field, fields() (+10 more)

### Community 56 - "Community 56"
Cohesion: 0.13
Nodes (17): build_plan(), _check_capacities(), compare_offers(), Issue, line_issues(), Need, _need_map(), Offer (+9 more)

### Community 57 - "Community 57"
Cohesion: 0.12
Nodes (16): build_for(), cash_count_history(), _cell(), _cost_access(), _count_entry_matches(), _csv_head(), _csv_row(), journal() (+8 more)

### Community 58 - "Community 58"
Cohesion: 0.17
Nodes (16): check(), clean(), _clean_identity(), _clean_print(), load(), put(), _put_fields(), save() (+8 more)

### Community 59 - "Community 59"
Cohesion: 0.10
Nodes (5): AdaptiveSplit, FormBody, HeaderPlacement, PageFrame, scroll_content()

### Community 60 - "Community 60"
Cohesion: 0.13
Nodes (4): _amount(), FinancialDetailsDialog, ReceiveDialog, ReceiveModel

### Community 62 - "Community 62"
Cohesion: 0.15
Nodes (23): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_purchase_return, cost_allocations_return, purchase_return_lines (+15 more)

### Community 63 - "Community 63"
Cohesion: 0.15
Nodes (3): QuoteRevisionReasonDialog, SupplierQuoteDialog, _value()

### Community 64 - "Community 64"
Cohesion: 0.16
Nodes (14): address(), EmailConfig, EmailError, host_name(), render_template(), _single_line(), validate_config(), check_connection() (+6 more)

### Community 65 - "Community 65"
Cohesion: 0.15
Nodes (23): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+15 more)

### Community 66 - "Community 66"
Cohesion: 0.21
Nodes (14): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+6 more)

### Community 67 - "Community 67"
Cohesion: 0.09
Nodes (12): _balance_to(), collections(), count_variances(), installment_efficiency(), inventory_turnover(), _ledger_net(), purchase_returns(), returns() (+4 more)

### Community 68 - "Community 68"
Cohesion: 0.22
Nodes (21): allowed_states(), _calculation(), _customer(), _day(), _effective_state(), get_quote(), history(), _integer() (+13 more)

### Community 69 - "Community 69"
Cohesion: 0.16
Nodes (14): _check_customer(), _check_items(), _check_pricing(), compute_sale_totals(), _for_sale_line(), next_number_preview(), _payload_hash(), post_sale() (+6 more)

### Community 72 - "Community 72"
Cohesion: 0.13
Nodes (3): _extra_spec(), _ItemPopup, ItemSearch

### Community 74 - "Community 74"
Cohesion: 0.11
Nodes (9): Fact, guidance(), Guidance, GuidedError, NeedsConfirmation, _short_cash(), confirm_warnings(), refuse() (+1 more)

### Community 75 - "Community 75"
Cohesion: 0.16
Nodes (12): is_current(), _layer(), _nonneg(), nrv_unit(), NrvError, Restore, restore_on_return(), return_parts() (+4 more)

### Community 76 - "Community 76"
Cohesion: 0.17
Nodes (13): size_search_key(), _additional_detail(), detail_text(), entity_label(), _item_detail(), _item_tax(), _json_detail(), number() (+5 more)

### Community 77 - "Community 77"
Cohesion: 0.16
Nodes (12): _has_users(), _snapshot(), _apply_pragmas(), db_path(), _is_empty(), NestedTransaction, open_db(), open_reader() (+4 more)

### Community 78 - "Community 78"
Cohesion: 0.14
Nodes (13): collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract(), invoices_without_contract() (+5 more)

### Community 80 - "Community 80"
Cohesion: 0.15
Nodes (18): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+10 more)

### Community 81 - "Community 81"
Cohesion: 0.20
Nodes (13): cache_dir(), cache_path(), _delete(), open_writer(), over_caps(), quarantine(), _sidecars(), _stamp() (+5 more)

### Community 82 - "Community 82"
Cohesion: 0.14
Nodes (10): _balance(), _band(), dot_lots(), reorder_rows(), turnover(), net_value(), Turnover, variance_ledger() (+2 more)

### Community 83 - "Community 83"
Cohesion: 0.15
Nodes (8): cleanup_abandoned_pdfs(), _preview_folder(), _private_directory(), _reparse(), _staging_root(), temporary_pdf(), icon(), svg_file()

### Community 84 - "Community 84"
Cohesion: 0.10
Nodes (4): CustomerDialog, VehicleDialog, EmailContactField, ConsentCheckBox

### Community 85 - "Community 85"
Cohesion: 0.14
Nodes (10): add_table(), details(), is_atomic_value(), metrics(), note(), read_only_table(), records(), section() (+2 more)

### Community 88 - "Community 88"
Cohesion: 0.13
Nodes (5): import_needs(), _Receiver, run_async(), wait_all(), _Worker

### Community 89 - "Community 89"
Cohesion: 0.15
Nodes (9): encode(), schedule_key(), PostedReversal, ReversalError, reverse(), reversible(), _legacy_payload_hash(), _payload_hash() (+1 more)

### Community 90 - "Community 90"
Cohesion: 0.19
Nodes (12): _clean(), create(), CustomerError, delete(), _duplicate(), _from_row(), get(), has_documents() (+4 more)

### Community 91 - "Community 91"
Cohesion: 0.18
Nodes (11): collect_payment(), ContractError, Guarantor, _hash(), _payment_hash(), post_contract(), PostedContract, PostedPayment (+3 more)

### Community 92 - "Community 92"
Cohesion: 0.14
Nodes (3): arabic_latin_locale(), DateEdit, style_calendar()

### Community 94 - "Community 94"
Cohesion: 0.16
Nodes (14): _open_request(), prepare_rfq_preview(), prepare_sale_preview(), prepare_statement_preview(), rfq_recipients(), RfqPreview, RfqRecipients, sale_recipient() (+6 more)

### Community 95 - "Community 95"
Cohesion: 0.19
Nodes (13): _authorized_ids(), _day(), _eligible_ids(), _enabled_config(), prepare_reminder_preview(), _recipient(), reminder_count(), reminder_list_view() (+5 more)

### Community 96 - "Community 96"
Cohesion: 0.11
Nodes (8): action_row(), activate_button(), danger_button(), deferred_button(), icon_button(), InvoiceTotal, menu_button(), primary_button()

### Community 98 - "Community 98"
Cohesion: 0.16
Nodes (8): compute(), customer_figures(), financing_base(), _half_up(), InterestTax, InterestTaxError, split_monthly(), quote()

### Community 99 - "Community 99"
Cohesion: 0.22
Nodes (16): accounts, partners, partners_no_delete, treasury_movements, treasury_movements_no_delete, treasury_movements_no_update, opening_balance_lines_new, treasury_movements_no_delete (+8 more)

### Community 100 - "Community 100"
Cohesion: 0.21
Nodes (16): audit_log, audit_log_time, backup_runs_new, user_permissions, users, sale_quote_events, sale_quote_events_current, sale_quote_events_no_delete (+8 more)

### Community 101 - "Community 101"
Cohesion: 0.20
Nodes (16): inventory_writedown_lines, inventory_writedown_lines_layer, inventory_writedown_lines_no_delete, inventory_writedown_lines_no_update, inventory_writedowns, inventory_writedowns_final, inventory_writedowns_identity, inventory_writedowns_new_valuation (+8 more)

### Community 102 - "Community 102"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 104 - "Community 104"
Cohesion: 0.13
Nodes (6): create_party_from_search(), party_field(), phone_query(), QuickPartyDialog, QuickCustomerDialog, _NewSupplierDialog

### Community 106 - "Community 106"
Cohesion: 0.21
Nodes (15): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+7 more)

### Community 107 - "Community 107"
Cohesion: 0.17
Nodes (7): Efficiency, efficiency(), expected(), interest_register(), InterestRegister, late_contracts(), unrecognised()

### Community 108 - "Community 108"
Cohesion: 0.24
Nodes (8): _closed_month_end(), evaluate(), _has_generation(), PostedRecognition, recognise_in_tx(), recognise_month(), RecognitionError, _schedule_hash()

### Community 109 - "Community 109"
Cohesion: 0.22
Nodes (10): _basket(), _check_due_basis(), check_receipt_terms(), convert(), Converted, _pieces(), preview(), _receipt_pieces() (+2 more)

### Community 110 - "Community 110"
Cohesion: 0.23
Nodes (9): _check(), installment_tax_active(), last_change(), load(), needs_confirmation(), save(), _stored(), TaxSettings (+1 more)

### Community 111 - "Community 111"
Cohesion: 0.12
Nodes (8): choose_lots(), selected(), edit_matches(), edit_need(), apply(), MatchModel, show_feedback(), document_detail()

### Community 113 - "Community 113"
Cohesion: 0.12
Nodes (3): _HistoryModel, ReportModel, TupleModel

### Community 114 - "Community 114"
Cohesion: 0.13
Nodes (3): _button(), SessionPanel, StatusLed

### Community 115 - "Community 115"
Cohesion: 0.22
Nodes (8): build(), _cash_balance(), _effective_kinds(), _entries(), Flow, source_name(), Statement, table_rows()

### Community 117 - "Community 117"
Cohesion: 0.21
Nodes (13): defective_stock, defective_stock_frozen_columns, defective_stock_item, defective_stock_no_delete, defective_disposal_lines, defective_disposal_lines_immutable, defective_disposal_lines_no_delete, defective_disposal_lines_range (+5 more)

### Community 118 - "Community 118"
Cohesion: 0.23
Nodes (9): _alive(), _damaged(), _Gone, _lower_priority(), main(), _open_writer(), _prepare(), run() (+1 more)

### Community 119 - "Community 119"
Cohesion: 0.20
Nodes (7): allowed_prices(), base_prices(), effective(), get(), LotPriceError, set_prices(), tier_price()

### Community 120 - "Community 120"
Cohesion: 0.15
Nodes (8): _aligned(), _bp_text(), _change(), income(), previous_range(), _purchases_grouped(), sales_profit(), _unit()

### Community 121 - "Community 121"
Cohesion: 0.20
Nodes (10): approve(), AwardSaved, _basket_snapshot(), cancel_award(), _effective(), get_awards(), _last_award(), load_inputs() (+2 more)

### Community 122 - "Community 122"
Cohesion: 0.18
Nodes (10): _attempt(), begin(), can_view(), confirm(), Contact, finish(), _fresh(), history() (+2 more)

### Community 123 - "Community 123"
Cohesion: 0.28
Nodes (14): _authorize(), _document(), _identity(), prepare_return_preview(), _purchase_document(), _recipient(), return_recipient(), ReturnDocument (+6 more)

### Community 126 - "Community 126"
Cohesion: 0.20
Nodes (3): ClassifyDialog, _SegmentForm, ValueDialog

### Community 128 - "Community 128"
Cohesion: 0.18
Nodes (3): CancelPlanDialog, OfferAwardsDialog, SavedDocumentsDialog

### Community 130 - "Community 130"
Cohesion: 0.21
Nodes (7): allocate(), MoneyError, parse_money(), percent_of(), to_latin(), norm_ar(), scanner_fix()

### Community 131 - "Community 131"
Cohesion: 0.30
Nodes (11): BackupError, _discard(), _fsync(), _fsync_dir(), _keep_damaged(), _protect_restored_consents(), _protect_restored_email(), restore_file() (+3 more)

### Community 132 - "Community 132"
Cohesion: 0.23
Nodes (14): active_opening_lines, opening_balance_lines, opening_balance_lines_customer, opening_balance_lines_no_delete, opening_balance_lines_no_update, opening_balance_lines_supplier, opening_balances, opening_balances_no_delete (+6 more)

### Community 133 - "Community 133"
Cohesion: 0.21
Nodes (8): _actual(), _bp(), build(), Doc, _expected(), Share, Statement, table_rows()

### Community 134 - "Community 134"
Cohesion: 0.26
Nodes (8): _clean(), create(), delete(), _duplicate(), get(), has_documents(), SupplierError, update()

### Community 135 - "Community 135"
Cohesion: 0.17
Nodes (3): CustomerDocumentsDialog, ReverseDepositDialog, ReverseReceiptDialog

### Community 137 - "Community 137"
Cohesion: 0.24
Nodes (6): _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek(), save_dek()

### Community 138 - "Community 138"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 139 - "Community 139"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 140 - "Community 140"
Cohesion: 0.22
Nodes (8): account_balance(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry(), unbalanced_entries(), valid_date()

### Community 141 - "Community 141"
Cohesion: 0.22
Nodes (5): collect(), slot(), display_labeler(), Figures, _labeler()

### Community 142 - "Community 142"
Cohesion: 0.22
Nodes (6): earlier_invoice_qty(), item_prices(), return_docs(), ReturnDoc, supplier_labels(), supplier_volumes()

### Community 143 - "Community 143"
Cohesion: 0.26
Nodes (3): Supplier, SupplierDialog, SuppliersPage

### Community 147 - "Community 147"
Cohesion: 0.22
Nodes (4): _authenticated(), check_connection(), deliver(), prepare_message()

### Community 148 - "Community 148"
Cohesion: 0.29
Nodes (6): _check_rate(), CorruptSchedule, _day(), decode(), _int(), _month()

### Community 149 - "Community 149"
Cohesion: 0.24
Nodes (9): fmt(), ltr(), advisory_term_details(), amount(), discount(), show_offer_terms(), combo(), read_terms() (+1 more)

### Community 150 - "Community 150"
Cohesion: 0.18
Nodes (5): close_reads(), disable(), enable(), is_transient(), Store

### Community 151 - "Community 151"
Cohesion: 0.28
Nodes (12): installment_return_adjustments, installment_return_adjustments_contract, installment_return_adjustments_no_delete, installment_return_adjustments_no_update, installment_return_allocations, installment_return_allocations_no_delete, installment_return_allocations_no_update, installment_return_allocations_row (+4 more)

### Community 152 - "Community 152"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 153 - "Community 153"
Cohesion: 0.32
Nodes (8): applied(), _checksum(), current_version(), load_migrations(), migrate(), Migration, MigrationError, pending()

### Community 154 - "Community 154"
Cohesion: 0.17
Nodes (6): disposal_lines(), history(), _like(), origin(), rows(), totals()

### Community 155 - "Community 155"
Cohesion: 0.27
Nodes (9): _allowed_kinds(), _condition(), Hit, _parameters(), _pattern(), _query(), resolve(), search() (+1 more)

### Community 156 - "Community 156"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 157 - "Community 157"
Cohesion: 0.18
Nodes (4): acquire(), release_all(), _try_lock(), setup_logging()

### Community 159 - "Community 159"
Cohesion: 0.21
Nodes (6): held_lots(), _held_lots(), _joins(), live_oldest_dot(), lot_facts(), per_item()

### Community 160 - "Community 160"
Cohesion: 0.22
Nodes (4): _money(), _qty(), RepairDialog, _today_edit()

### Community 161 - "Community 161"
Cohesion: 0.23
Nodes (3): AdaptiveCards, AppearanceTab, ShortcutsTab

### Community 166 - "Community 166"
Cohesion: 0.24
Nodes (5): age_weeks(), DotError, mfg_key(), parse_dot(), _week_start()

### Community 167 - "Community 167"
Cohesion: 0.20
Nodes (4): parse_percent(), reserve_for(), ShareError, split()

### Community 168 - "Community 168"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 169 - "Community 169"
Cohesion: 0.27
Nodes (7): build(), sections(), Line, _rows(), Section, Statement, table_rows()

### Community 171 - "Community 171"
Cohesion: 0.23
Nodes (4): apply(), BackfillError, Plan, plan()

### Community 172 - "Community 172"
Cohesion: 0.23
Nodes (7): balance(), confirm(), _confirm_in_transaction(), confirm_revision_quantities(), context(), enabled(), prepare()

### Community 173 - "Community 173"
Cohesion: 0.18
Nodes (7): current_revisions(), get_offer(), history(), identity_for_revision(), list_offers(), offer_total(), reuse_items()

### Community 176 - "Community 176"
Cohesion: 0.20
Nodes (3): _combo(), PurchaseVatDialog, SupplierVatFields

### Community 181 - "Community 181"
Cohesion: 0.24
Nodes (3): hash_password(), new_recovery_key(), verify_password()

### Community 182 - "Community 182"
Cohesion: 0.29
Nodes (5): _int(), purchase_line_split(), resolve_rate(), split_inclusive(), tax_on_exclusive()

### Community 183 - "Community 183"
Cohesion: 0.24
Nodes (5): mobile(), national_id(), suggest_item_code(), tire_size(), ValidationError

### Community 184 - "Community 184"
Cohesion: 0.29
Nodes (9): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date, safe_counts, safe_counts_no_delete, safe_counts_no_update (+1 more)

### Community 185 - "Community 185"
Cohesion: 0.29
Nodes (6): can_see_purchases(), history(), ItemReference, _point(), PricePoint, references()

### Community 186 - "Community 186"
Cohesion: 0.25
Nodes (4): _context(), prepare(), QuotePreview, recipient()

### Community 187 - "Community 187"
Cohesion: 0.35
Nodes (8): _authorize(), _document(), installment_receipts(), prepare_receipt_preview(), receipt_recipient(), ReceiptDocument, ReceiptPreview, ReceiptRecipient

### Community 193 - "Community 193"
Cohesion: 0.29
Nodes (5): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units()

### Community 194 - "Community 194"
Cohesion: 0.29
Nodes (5): Statement, statement(), StatementRow, summarize(), unassigned()

### Community 195 - "Community 195"
Cohesion: 0.31
Nodes (8): customer_receipts, customer_receipts_no_delete, customer_receipts_no_update, idx_customer_receipts_customer, bank_reconciliations, bank_reconciliations_no_delete, bank_reconciliations_no_update, bank_reconciliations_one_per_date

### Community 196 - "Community 196"
Cohesion: 0.29
Nodes (9): purchase_rfq_links, purchase_rfq_links_award, purchase_rfq_links_no_delete, purchase_rfq_links_no_update, purchase_rfq_links_valid, rfq_award_cancellations_not_received, rfq_awards_one_effective, rfq_revisions_blocked_by_award (+1 more)

### Community 197 - "Community 197"
Cohesion: 0.29
Nodes (4): build(), Row, Statement, table_rows()

### Community 209 - "Community 209"
Cohesion: 0.28
Nodes (4): allocate(), check_payments(), Payment, SaleRuleError

### Community 210 - "Community 210"
Cohesion: 0.28
Nodes (3): get_invoice(), InvoiceLine, InvoiceView

### Community 211 - "Community 211"
Cohesion: 0.31
Nodes (8): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, item_attrs, item_attrs_key_value, item_fields, items_kind, items_name_norm

### Community 212 - "Community 212"
Cohesion: 0.42
Nodes (8): installment_payment_lines, installment_payment_lines_no_delete, installment_payment_lines_no_update, installment_payment_lines_row, installment_payments, installment_payments_contract, installment_payments_no_delete, installment_payments_no_update

### Community 213 - "Community 213"
Cohesion: 0.44
Nodes (8): active_interest_recognitions, interest_recognition_reversals, interest_recognition_reversals_no_delete, interest_recognition_reversals_no_update, interest_recognitions, interest_recognitions_no_delete, interest_recognitions_no_update, interest_recognitions_period

### Community 222 - "Community 222"
Cohesion: 0.36
Nodes (5): field(), Field, field_label(), kv_row(), ro_field()

### Community 223 - "Community 223"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 224 - "Community 224"
Cohesion: 0.39
Nodes (7): whatsapp_consents, whatsapp_customer_consent_active, whatsapp_customer_consent_history, whatsapp_customer_consent_invalidate, whatsapp_supplier_consent_active, whatsapp_supplier_consent_history, whatsapp_supplier_consent_invalidate

### Community 225 - "Community 225"
Cohesion: 0.50
Nodes (5): backups_dir(), data_dir(), db_path(), logs_dir(), looks_synced_or_network()

### Community 226 - "Community 226"
Cohesion: 0.43
Nodes (3): SaleLineIn, SellDialog, post()

### Community 227 - "Community 227"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 233 - "Community 233"
Cohesion: 0.38
Nodes (3): hidden_columns(), leaks(), requires_cost()

### Community 235 - "Community 235"
Cohesion: 0.43
Nodes (3): events(), reconcile(), record_in_tx()

### Community 236 - "Community 236"
Cohesion: 0.52
Nodes (5): approve(), _arguments(), Comparison, load(), _load()

### Community 237 - "Community 237"
Cohesion: 0.38
Nodes (3): _like(), lots(), summary()

### Community 243 - "Community 243"
Cohesion: 0.40
Nodes (5): app_meta, backup_runs, backup_runs_time, settings, backup_runs_time

### Community 244 - "Community 244"
Cohesion: 0.40
Nodes (3): account_choices(), param_choices(), vat()

### Community 250 - "Community 250"
Cohesion: 0.60
Nodes (4): journal_entries_period_locked, period_locks, period_locks_no_delete, period_locks_no_update

### Community 251 - "Community 251"
Cohesion: 0.70
Nodes (4): customer_deposits, customer_deposits_no_delete, customer_deposits_no_update, idx_customer_deposits_customer

## Knowledge Gaps
- **131 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Modal` connect `Community 15` to `Community 0`, `Community 128`, `Community 255`, `Community 261`, `Community 5`, `Community 135`, `Community 8`, `Community 265`, `Community 6`, `Community 14`, `Community 144`, `Community 149`, `Community 32`, `Community 37`, `Community 38`, `Community 42`, `Community 174`, `Community 175`, `Community 176`, `Community 188`, `Community 60`, `Community 190`, `Community 63`, `Community 201`, `Community 73`, `Community 204`, `Community 79`, `Community 84`, `Community 214`, `Community 215`, `Community 216`, `Community 87`, `Community 221`, `Community 104`, `Community 232`, `Community 239`, `Community 112`, `Community 111`, `Community 240`, `Community 125`, `Community 126`, `Community 127`?**
  _High betweenness centrality (0.040) - this node is a cross-community bridge._
- **Are the 92 inferred relationships involving `WhatsAppError` (e.g. with `main()` and `configured_message()`) actually correct?**
  _`WhatsAppError` has 92 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.058823529411764705 - nodes in this community are weakly interconnected._
- **Why does `DateEdit` connect `Community 92` to `Community 256`, `Community 2`, `Community 5`, `Community 6`, `Community 8`, `Community 11`, `Community 14`, `Community 15`, `Community 20`, `Community 21`, `Community 25`, `Community 160`, `Community 32`, `Community 165`, `Community 38`, `Community 44`, `Community 49`, `Community 179`, `Community 60`, `Community 188`, `Community 61`, `Community 63`, `Community 73`, `Community 206`, `Community 232`, `Community 249`, `Community 255`?**
  _High betweenness centrality (0.030) - this node is a cross-community bridge._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.054527750730282376 - nodes in this community are weakly interconnected._
- **Why does `PosPage` connect `Community 1` to `Community 96`, `Community 97`, `Community 130`, `Community 226`, `Community 163`, `Community 69`, `Community 70`, `Community 199`, `Community 71`, `Community 72`, `Community 205`, `Community 174`, `Community 208`, `Community 116`, `Community 59`?**
  _High betweenness centrality (0.029) - this node is a cross-community bridge._
- **Should `Community 2` be split into smaller, more focused modules?**
  _Cohesion score 0.05134575569358178 - nodes in this community are weakly interconnected._