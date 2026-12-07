# Graph Report - morv  (2026-12-07)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 5700 nodes · 12674 edges · 336 communities (183 shown, 153 thin omitted)
- Extraction: 93% EXTRACTED · 7% INFERRED · 0% AMBIGUOUS · INFERRED: 899 edges (avg confidence: 0.93)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `9f5e61c1`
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
- Community 178
- Community 179
- Community 180
- Community 181
- Community 182
- Community 183
- Community 185
- Community 186
- Community 187
- Community 188
- Community 189
- Community 190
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
- Community 218
- Community 219
- Community 220
- Community 221
- Community 222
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
- Community 257
- Community 258
- Community 259
- Community 260
- Community 261
- Community 262
- Community 263
- Community 264
- Community 265
- Community 266
- Community 268
- Community 269
- Community 270
- Community 272
- Community 273
- Community 274
- Community 275
- Community 276
- Community 277
- Community 278
- Community 279
- Community 280
- Community 281
- Community 282
- Community 283
- Community 285
- Community 286
- Community 287
- Community 288
- Community 289
- Community 290
- Community 291
- Community 292
- Community 293
- Community 294
- Community 295
- Community 296
- Community 298
- Community 299
- Community 300
- Community 303

## God Nodes (most connected - your core abstractions)
1. `WhatsAppError` - 106 edges
2. `Modal` - 89 edges
3. `PosPage` - 80 edges
4. `RfqError` - 73 edges
5. `Table` - 64 edges
6. `ListPage` - 59 edges
7. `RfqPage` - 59 edges
8. `users` - 59 edges
9. `WorkspaceEditor` - 58 edges
10. `EmailError` - 52 edges

## Surprising Connections (you probably didn't know these)
- `apply()` --uses--> `EmailError`  [INFERRED]
  infra/email_contacts.py → core/email_policy.py
- `current_recipient()` --uses--> `EmailError`  [INFERRED]
  infra/email_contacts.py → core/email_policy.py
- `revoke_restored()` --uses--> `EmailError`  [INFERRED]
  infra/email_contacts.py → core/email_policy.py
- `read_terms()` --uses--> `Discount`  [INFERRED]
  ui/rfq_fields.py → core/rfq.py
- `identity_for_revision()` --uses--> `RfqError`  [INFERRED]
  infra/supplier_offers.py → core/rfq.py

## Import Cycles
- None detected.

## Communities (336 total, 153 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.06
Nodes (51): _band(), body_html(), _contact_bar(), content_px(), Document, document_html(), footer_html(), _gap() (+43 more)

### Community 1 - "Community 1"
Cohesion: 0.05
Nodes (21): _check_installment_vat(), _defective_sale_parts(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _open_request(), _Part, _payload_hash() (+13 more)

### Community 2 - "Community 2"
Cohesion: 0.05
Nodes (5): InvoiceLineTable, _money_text(), SaleQuoteDialog, SaleQuotesPage, SalesWorkspace

### Community 3 - "Community 3"
Cohesion: 0.06
Nodes (37): _check_backing(), DepositError, _digest(), history(), _key(), _lines(), _post(), post_document() (+29 more)

### Community 4 - "Community 4"
Cohesion: 0.05
Nodes (58): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, customers, customers_name_norm, item_attrs, item_attrs_key_value, item_fields (+50 more)

### Community 5 - "Community 5"
Cohesion: 0.06
Nodes (29): applied(), _checksum(), current_version(), load_migrations(), migrate(), Migration, MigrationError, pending() (+21 more)

### Community 6 - "Community 6"
Cohesion: 0.06
Nodes (57): items, cost_layers, cost_layers_fixed, cost_layers_no_delete, cost_layers_open, purchase_lines, stock_lots, stock_lots_fixed (+49 more)

### Community 8 - "Community 8"
Cohesion: 0.04
Nodes (16): InterestRecognitionDialog, LotPriceDialog, ask(), Confirm, _ContentFitFilter, info(), Message, Modal (+8 more)

### Community 9 - "Community 9"
Cohesion: 0.06
Nodes (32): _allocate(), calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end() (+24 more)

### Community 10 - "Community 10"
Cohesion: 0.07
Nodes (24): _defective_value(), _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total() (+16 more)

### Community 11 - "Community 11"
Cohesion: 0.07
Nodes (18): _clean(), create(), Customer, CustomerError, delete(), _duplicate(), _from_row(), get() (+10 more)

### Community 12 - "Community 12"
Cohesion: 0.09
Nodes (34): is_complete(), run_first_setup(), SetupError, _active_managers(), audit(), audit_rows(), AuthError, change_own_password() (+26 more)

### Community 13 - "Community 13"
Cohesion: 0.09
Nodes (29): account_statement(), balance_sheet(), bank_reconciliations(), build(), cash_flow(), credit_aging(), daily_sales(), deposit_balances() (+21 more)

### Community 14 - "Community 14"
Cohesion: 0.09
Nodes (25): hash_password(), new_recovery_key(), verify_password(), _b64(), _check_ring(), _derive(), fingerprint(), _hash_file() (+17 more)

### Community 15 - "Community 15"
Cohesion: 0.08
Nodes (43): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, journal_entries, journal_entries_no_delete, journal_entries_no_update (+35 more)

### Community 16 - "Community 16"
Cohesion: 0.09
Nodes (26): AdjustLine, _digest(), _entry_lines(), _gain_cost(), _gain_writedown(), history(), link_gains(), _new_header() (+18 more)

### Community 17 - "Community 17"
Cohesion: 0.10
Nodes (24): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), opening_of() (+16 more)

### Community 18 - "Community 18"
Cohesion: 0.05
Nodes (10): DocumentEditor, NeedsEditor, PurchaseReturnEditor, QuantityEditor, DecisionEditor, ChoiceQuantityEditor, MatchEditor, QuoteDraftEditor (+2 more)

### Community 19 - "Community 19"
Cohesion: 0.09
Nodes (5): _cell_text(), ReportsPage, publish(), done(), _Rows

### Community 20 - "Community 20"
Cohesion: 0.11
Nodes (27): _account_ok(), add_partner(), close_and_hand_over(), _digest(), expense_accounts(), _key(), list_partners(), movement_info() (+19 more)

### Community 21 - "Community 21"
Cohesion: 0.08
Nodes (25): _balance_to(), build_for(), cash_count_history(), _cell(), _cost_access(), _count_entry_matches(), count_variances(), _csv_head() (+17 more)

### Community 22 - "Community 22"
Cohesion: 0.12
Nodes (26): authorize(), classify(), _common(), DefectiveError, _digest(), Disposal, has_later(), impair() (+18 more)

### Community 23 - "Community 23"
Cohesion: 0.11
Nodes (33): BackupInfo, BackupResult, change_backup_password(), _checked_device_dek(), copy_to_usb(), create_backup(), device_dek(), device_key_state() (+25 more)

### Community 24 - "Community 24"
Cohesion: 0.13
Nodes (31): _apply(), approve(), cancel(), _check_history(), _close(), _close_requests(), _commercial_gate(), _day() (+23 more)

### Community 26 - "Community 26"
Cohesion: 0.09
Nodes (3): opener_button(), ChartPoint, can_preview_statement()

### Community 27 - "Community 27"
Cohesion: 0.09
Nodes (4): DashboardPage, on_done(), kpi_destination(), LineChart

### Community 28 - "Community 28"
Cohesion: 0.12
Nodes (3): fmt(), QuoteDialog, QuoteOptionsDialog

### Community 30 - "Community 30"
Cohesion: 0.10
Nodes (36): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+28 more)

### Community 32 - "Community 32"
Cohesion: 0.11
Nodes (36): comparison_cycles, comparison_cycles_has_inputs, comparison_cycles_new_open, comparison_cycles_no_delete, comparison_cycles_seal_only, comparison_match_availability_snapshot, comparison_match_valid, comparison_matches (+28 more)

### Community 33 - "Community 33"
Cohesion: 0.10
Nodes (23): _age(), build_plan(), _candidate_quantities(), _check_capacities(), compare_offers(), dot_notes(), Issue, line_issues() (+15 more)

### Community 34 - "Community 34"
Cohesion: 0.12
Nodes (24): post_invoice_with_payment(), PostedPurchase, _allocate_freight(), _check_items(), _Checked, compute_allocations(), compute_line_taxes(), last_cost() (+16 more)

### Community 35 - "Community 35"
Cohesion: 0.12
Nodes (15): cancel(), _digest(), drifted(), gaps(), history(), _key(), latest(), program_balance() (+7 more)

### Community 36 - "Community 36"
Cohesion: 0.09
Nodes (34): rfq_award_balances, rfq_award_cancellations, rfq_award_cancellations_line, rfq_award_cancellations_no_delete, rfq_award_cancellations_no_update, rfq_award_cancellations_valid, rfq_award_lines, rfq_award_lines_no_delete (+26 more)

### Community 37 - "Community 37"
Cohesion: 0.12
Nodes (20): available_lots(), book_value(), check_picks(), _check_picks(), consume_layer(), consumption_lines(), has_column(), has_release() (+12 more)

### Community 38 - "Community 38"
Cohesion: 0.09
Nodes (10): ButtonHighlight, ControlFeedback, install(), apply(), available_fonts(), colors(), load_bundled_fonts(), palette() (+2 more)

### Community 39 - "Community 39"
Cohesion: 0.11
Nodes (31): rfq_invites, rfq_invites_append_open, rfq_invites_no_delete, rfq_invites_no_update, rfq_invites_supplier, rfq_lines, rfq_lines_append_open, rfq_lines_item (+23 more)

### Community 40 - "Community 40"
Cohesion: 0.11
Nodes (26): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+18 more)

### Community 41 - "Community 41"
Cohesion: 0.14
Nodes (12): decode_line(), decode_terms(), Discount, encode(), integer(), OrderDiscount, QuantityPrice, QuoteLine (+4 more)

### Community 42 - "Community 42"
Cohesion: 0.17
Nodes (21): apply_card(), card_state(), _card_state(), CardConsent, check_card(), _check_recipient(), Consent, consented_phones() (+13 more)

### Community 44 - "Community 44"
Cohesion: 0.09
Nodes (3): DocumentDraftDialog, DocumentTableDialog, _DraftFormScroll

### Community 45 - "Community 45"
Cohesion: 0.12
Nodes (10): QuoteHistoryDialog, _destination(), _export(), _filename(), _identity(), open_document(), quote_document(), QuoteDocumentPreview (+2 more)

### Community 46 - "Community 46"
Cohesion: 0.12
Nodes (11): blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period(), Locked, LockError, _require() (+3 more)

### Community 47 - "Community 47"
Cohesion: 0.10
Nodes (23): app_meta, backup_runs, backup_runs_time, settings, audit_log, audit_log_time, backup_runs_new, backup_runs_time (+15 more)

### Community 48 - "Community 48"
Cohesion: 0.14
Nodes (26): accounts, partners, partners_no_delete, treasury_movements, treasury_movements_no_delete, treasury_movements_no_update, active_opening_lines, opening_balance_lines (+18 more)

### Community 52 - "Community 52"
Cohesion: 0.08
Nodes (4): size_search_key(), _like(), lots(), summary()

### Community 53 - "Community 53"
Cohesion: 0.14
Nodes (19): _document(), export_pdf(), export_xlsx(), band(), put(), text_height(), _footer_html(), _header_html() (+11 more)

### Community 54 - "Community 54"
Cohesion: 0.15
Nodes (16): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+8 more)

### Community 55 - "Community 55"
Cohesion: 0.20
Nodes (25): _append_request(), cancel_request(), _current(), get_quote(), get_request(), _hash(), _incoming_revision_requires_reason(), invited_responses() (+17 more)

### Community 56 - "Community 56"
Cohesion: 0.17
Nodes (16): check(), clean(), _clean_identity(), _clean_print(), load(), put(), _put_fields(), save() (+8 more)

### Community 57 - "Community 57"
Cohesion: 0.11
Nodes (4): AdaptiveSplit, FormBody, InvoiceWorkspace, scroll_content()

### Community 58 - "Community 58"
Cohesion: 0.15
Nodes (23): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_purchase_return, cost_allocations_return, purchase_return_lines (+15 more)

### Community 59 - "Community 59"
Cohesion: 0.15
Nodes (3): QuoteRevisionReasonDialog, SupplierQuoteDialog, _value()

### Community 60 - "Community 60"
Cohesion: 0.15
Nodes (3): BackupTab, SecretDialog, ShowKeyDialog

### Community 61 - "Community 61"
Cohesion: 0.21
Nodes (14): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+6 more)

### Community 62 - "Community 62"
Cohesion: 0.12
Nodes (13): can_see_purchases(), history(), ItemReference, _point(), PricePoint, references(), current_revisions(), get_offer() (+5 more)

### Community 63 - "Community 63"
Cohesion: 0.22
Nodes (21): allowed_states(), _calculation(), _customer(), _day(), _effective_state(), get_quote(), history(), _integer() (+13 more)

### Community 64 - "Community 64"
Cohesion: 0.16
Nodes (14): _check_customer(), _check_items(), _check_pricing(), compute_sale_totals(), _for_sale_line(), next_number_preview(), _payload_hash(), post_sale() (+6 more)

### Community 66 - "Community 66"
Cohesion: 0.11
Nodes (9): Fact, guidance(), Guidance, GuidedError, NeedsConfirmation, _short_cash(), confirm_warnings(), refuse() (+1 more)

### Community 67 - "Community 67"
Cohesion: 0.16
Nodes (12): is_current(), _layer(), _nonneg(), nrv_unit(), NrvError, Restore, restore_on_return(), return_parts() (+4 more)

### Community 68 - "Community 68"
Cohesion: 0.12
Nodes (9): parse_percent(), reserve_for(), ShareError, split(), _int(), purchase_line_split(), resolve_rate(), split_inclusive() (+1 more)

### Community 69 - "Community 69"
Cohesion: 0.23
Nodes (18): BackupError, _copy_to_usb(), _discard(), _forget_usb_stage(), _fsync(), _fsync_dir(), _keep_damaged(), _protect_restored_consents() (+10 more)

### Community 70 - "Community 70"
Cohesion: 0.14
Nodes (13): collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract(), invoices_without_contract() (+5 more)

### Community 71 - "Community 71"
Cohesion: 0.14
Nodes (11): _balance(), _band(), dot_lots(), reorder_items(), reorder_rows(), turnover(), net_value(), Turnover (+3 more)

### Community 72 - "Community 72"
Cohesion: 0.15
Nodes (4): price_basket(), CompareDialog, Row, load()

### Community 73 - "Community 73"
Cohesion: 0.09
Nodes (4): _HistoryModel, ReportModel, QuoteDraftModel, TupleModel

### Community 74 - "Community 74"
Cohesion: 0.16
Nodes (10): download(), identity(), open_print(), open_whatsapp(), _RecipientPicker, request_document(), request_table(), RequestPrintPreview (+2 more)

### Community 76 - "Community 76"
Cohesion: 0.13
Nodes (12): advisory_term_details(), show_offer_terms(), combo(), term_fields(), details(), is_atomic_value(), metrics(), note() (+4 more)

### Community 77 - "Community 77"
Cohesion: 0.12
Nodes (4): _AttachmentWhatsAppPreview, sale_attachment(), SaleWhatsAppPreview, _save_pdf()

### Community 78 - "Community 78"
Cohesion: 0.16
Nodes (15): day(), period(), RfqError, approve(), _arguments(), Comparison, load(), _load() (+7 more)

### Community 79 - "Community 79"
Cohesion: 0.17
Nodes (11): _has_users(), _apply_pragmas(), db_path(), _is_empty(), NestedTransaction, open_db(), open_reader(), read_app_id() (+3 more)

### Community 80 - "Community 80"
Cohesion: 0.20
Nodes (13): cache_dir(), cache_path(), _delete(), open_writer(), over_caps(), quarantine(), _sidecars(), _stamp() (+5 more)

### Community 81 - "Community 81"
Cohesion: 0.16
Nodes (11): _alive(), _command(), _damaged(), _Gone, _lower_priority(), main(), _open_writer(), _prepare() (+3 more)

### Community 82 - "Community 82"
Cohesion: 0.15
Nodes (8): cleanup_abandoned_pdfs(), _preview_folder(), _private_directory(), _reparse(), _staging_root(), temporary_pdf(), icon(), svg_file()

### Community 83 - "Community 83"
Cohesion: 0.15
Nodes (6): EmailComposeDialog, EmailDocumentPicker, _identity(), _make_pdf(), open_documents(), open_ref()

### Community 84 - "Community 84"
Cohesion: 0.16
Nodes (4): ClassifyDialog, _SegmentForm, SupplierReturnDialog, ValueDialog

### Community 85 - "Community 85"
Cohesion: 0.11
Nodes (10): ask(), chip(), confirm_discard_invoice(), form(), kbd(), kpi_tile(), muted(), muted_icon() (+2 more)

### Community 87 - "Community 87"
Cohesion: 0.16
Nodes (11): allocate(), MoneyError, parse_money(), percent_of(), to_latin(), ltr(), norm_ar(), scanner_fix() (+3 more)

### Community 88 - "Community 88"
Cohesion: 0.17
Nodes (10): chat_url(), normalize_phone(), render_message(), replace(), WhatsAppError, load(), reminder_context(), reminder_phone() (+2 more)

### Community 89 - "Community 89"
Cohesion: 0.18
Nodes (19): purchase_request_line_insert, purchase_request_line_no_delete, purchase_request_line_no_update, purchase_request_lines, purchase_request_no_delete, purchase_request_no_update, purchase_request_revision_insert, purchase_request_revision_no_delete (+11 more)

### Community 90 - "Community 90"
Cohesion: 0.18
Nodes (11): collect_payment(), ContractError, Guarantor, _hash(), _payment_hash(), post_contract(), PostedContract, PostedPayment (+3 more)

### Community 91 - "Community 91"
Cohesion: 0.14
Nodes (9): first_shortfall(), held_lots(), _held_lots(), live_oldest_dot(), lot_facts(), _negative_days(), negative_history(), _paths() (+1 more)

### Community 92 - "Community 92"
Cohesion: 0.21
Nodes (13): _additional_detail(), detail_text(), _email_detail(), entity_label(), _item_detail(), _item_tax(), _json_detail(), number() (+5 more)

### Community 94 - "Community 94"
Cohesion: 0.16
Nodes (7): _count(), export_template(), ImportedQuote, _money(), read_quote(), _require(), _text()

### Community 96 - "Community 96"
Cohesion: 0.25
Nodes (15): _award(), choices(), _document(), _id(), _logo_digest(), _offer(), _one(), _payment() (+7 more)

### Community 97 - "Community 97"
Cohesion: 0.16
Nodes (14): _open_request(), prepare_rfq_preview(), prepare_sale_preview(), prepare_statement_preview(), rfq_recipients(), RfqPreview, RfqRecipients, sale_recipient() (+6 more)

### Community 98 - "Community 98"
Cohesion: 0.19
Nodes (13): _authorized_ids(), _day(), _eligible_ids(), _enabled_config(), prepare_reminder_preview(), _recipient(), reminder_count(), reminder_list_view() (+5 more)

### Community 100 - "Community 100"
Cohesion: 0.15
Nodes (4): CustomFieldDialog, ItemFieldsTab, RestoreConfirmDialog, Notice

### Community 103 - "Community 103"
Cohesion: 0.16
Nodes (8): compute(), customer_figures(), financing_base(), _half_up(), InterestTax, InterestTaxError, split_monthly(), quote()

### Community 104 - "Community 104"
Cohesion: 0.12
Nodes (3): BackupStatus, snapshot(), read_terms()

### Community 105 - "Community 105"
Cohesion: 0.20
Nodes (16): inventory_writedown_lines, inventory_writedown_lines_layer, inventory_writedown_lines_no_delete, inventory_writedown_lines_no_update, inventory_writedowns, inventory_writedowns_final, inventory_writedowns_identity, inventory_writedowns_new_valuation (+8 more)

### Community 106 - "Community 106"
Cohesion: 0.22
Nodes (13): _current(), _day(), get(), _get(), _id(), Line, needs(), recipient_name() (+5 more)

### Community 107 - "Community 107"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 111 - "Community 111"
Cohesion: 0.18
Nodes (11): main(), do_logout(), do_restore(), _scheduled(), _scheduled_done(), show_login(), _mark(), open_main_db() (+3 more)

### Community 112 - "Community 112"
Cohesion: 0.21
Nodes (15): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+7 more)

### Community 113 - "Community 113"
Cohesion: 0.21
Nodes (15): credential_token(), attachment_filename(), attempt_status(), begin(), filename(), finish(), _key(), previous() (+7 more)

### Community 114 - "Community 114"
Cohesion: 0.17
Nodes (7): Efficiency, efficiency(), expected(), interest_register(), InterestRegister, late_contracts(), unrecognised()

### Community 115 - "Community 115"
Cohesion: 0.24
Nodes (8): _closed_month_end(), evaluate(), _has_generation(), PostedRecognition, recognise_in_tx(), recognise_month(), RecognitionError, _schedule_hash()

### Community 116 - "Community 116"
Cohesion: 0.18
Nodes (10): approve(), AwardSaved, _basket_snapshot(), cancel_award(), _effective(), get_awards(), _last_award(), load_inputs() (+2 more)

### Community 117 - "Community 117"
Cohesion: 0.22
Nodes (10): _basket(), _check_due_basis(), check_receipt_terms(), convert(), Converted, _pieces(), preview(), _receipt_pieces() (+2 more)

### Community 118 - "Community 118"
Cohesion: 0.24
Nodes (9): cancel_count(), count_safe(), Counted, days_since_count(), _digest(), gap(), latest_count(), _lines() (+1 more)

### Community 119 - "Community 119"
Cohesion: 0.24
Nodes (9): _clean(), create(), delete(), _duplicate(), get(), has_documents(), Supplier, SupplierError (+1 more)

### Community 120 - "Community 120"
Cohesion: 0.23
Nodes (9): _check(), installment_tax_active(), last_change(), load(), needs_confirmation(), save(), _stored(), TaxSettings (+1 more)

### Community 121 - "Community 121"
Cohesion: 0.18
Nodes (11): _attempt(), begin(), can_view(), confirm(), Contact, _contacts(), finish(), _fresh() (+3 more)

### Community 126 - "Community 126"
Cohesion: 0.17
Nodes (3): CancelPlanDialog, OfferAwardsDialog, SavedDocumentsDialog

### Community 127 - "Community 127"
Cohesion: 0.13
Nodes (3): _button(), SessionPanel, StatusLed

### Community 128 - "Community 128"
Cohesion: 0.17
Nodes (3): _Receiver, run_async(), _Worker

### Community 129 - "Community 129"
Cohesion: 0.22
Nodes (8): _check_rate(), CorruptSchedule, _day(), decode(), encode(), _int(), _month(), schedule_key()

### Community 130 - "Community 130"
Cohesion: 0.24
Nodes (5): License, LicenseStatus, LicenseStore, state_path(), _valid_time()

### Community 131 - "Community 131"
Cohesion: 0.21
Nodes (11): configured_message(), confirmed_phone(), parse_reminder_offsets(), preview_fields(), preview_template(), require_enabled(), require_reminder_consent(), validate_config() (+3 more)

### Community 132 - "Community 132"
Cohesion: 0.22
Nodes (8): build(), _cash_balance(), _effective_kinds(), _entries(), Flow, source_name(), Statement, table_rows()

### Community 133 - "Community 133"
Cohesion: 0.21
Nodes (13): defective_stock, defective_stock_frozen_columns, defective_stock_item, defective_stock_no_delete, defective_disposal_lines, defective_disposal_lines_immutable, defective_disposal_lines_no_delete, defective_disposal_lines_range (+5 more)

### Community 134 - "Community 134"
Cohesion: 0.20
Nodes (7): allowed_prices(), base_prices(), effective(), get(), LotPriceError, set_prices(), tier_price()

### Community 135 - "Community 135"
Cohesion: 0.28
Nodes (14): _authorize(), _document(), _identity(), prepare_return_preview(), _purchase_document(), _recipient(), return_recipient(), ReturnDocument (+6 more)

### Community 141 - "Community 141"
Cohesion: 0.23
Nodes (7): can_view_history(), _document_label(), handoff(), last_reminder_text(), open_history(), _status_label(), WhatsAppHistoryDialog

### Community 142 - "Community 142"
Cohesion: 0.20
Nodes (7): _decode(), _hex(), LicenseError, _timestamp(), verify_token(), device_code(), _os_identity()

### Community 143 - "Community 143"
Cohesion: 0.21
Nodes (8): _actual(), _bp(), build(), Doc, _expected(), Share, Statement, table_rows()

### Community 144 - "Community 144"
Cohesion: 0.18
Nodes (9): account(), check_connection(), invalidate_credential(), load(), require_settings(), save(), apply(), current_recipient() (+1 more)

### Community 145 - "Community 145"
Cohesion: 0.16
Nodes (6): acquire(), release_all(), scoped_lock(), _try_lock(), setup_logging(), _hook()

### Community 146 - "Community 146"
Cohesion: 0.17
Nodes (3): CustomerDocumentsDialog, ReverseDepositDialog, ReverseReceiptDialog

### Community 148 - "Community 148"
Cohesion: 0.19
Nodes (3): NeedsMixin, choose_lots(), selected()

### Community 150 - "Community 150"
Cohesion: 0.24
Nodes (6): _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek(), save_dek()

### Community 151 - "Community 151"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 152 - "Community 152"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 153 - "Community 153"
Cohesion: 0.21
Nodes (5): _authenticated(), check_connection(), _connection_error(), deliver(), prepare_message()

### Community 154 - "Community 154"
Cohesion: 0.22
Nodes (8): account_balance(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry(), unbalanced_entries(), valid_date()

### Community 155 - "Community 155"
Cohesion: 0.22
Nodes (5): collect(), slot(), display_labeler(), Figures, _labeler()

### Community 156 - "Community 156"
Cohesion: 0.22
Nodes (6): earlier_invoice_qty(), item_prices(), return_docs(), ReturnDoc, supplier_labels(), supplier_volumes()

### Community 157 - "Community 157"
Cohesion: 0.14
Nodes (6): collections(), installment_efficiency(), _ledger_net(), purchase_returns(), returns(), supplier_performance()

### Community 162 - "Community 162"
Cohesion: 0.20
Nodes (3): PlanMixin, _amount(), FinancialDetailsDialog

### Community 165 - "Community 165"
Cohesion: 0.23
Nodes (7): cumulative(), limits(), replay(), Segment, segments(), unit_values(), ex_vat()

### Community 166 - "Community 166"
Cohesion: 0.18
Nodes (5): close_reads(), disable(), enable(), is_transient(), Store

### Community 167 - "Community 167"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 168 - "Community 168"
Cohesion: 0.17
Nodes (6): disposal_lines(), history(), _like(), origin(), rows(), totals()

### Community 169 - "Community 169"
Cohesion: 0.27
Nodes (9): _allowed_kinds(), _condition(), Hit, _parameters(), _pattern(), _query(), resolve(), search() (+1 more)

### Community 170 - "Community 170"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 172 - "Community 172"
Cohesion: 0.18
Nodes (6): _ContainsCompleter, ltr_edit(), search_completer(), searchable_edit(), _SubmitLineEdit, trail_icon()

### Community 173 - "Community 173"
Cohesion: 0.23
Nodes (3): AdaptiveCards, AppearanceTab, ShortcutsTab

### Community 176 - "Community 176"
Cohesion: 0.24
Nodes (5): age_weeks(), DotError, mfg_key(), parse_dot(), _week_start()

### Community 177 - "Community 177"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 178 - "Community 178"
Cohesion: 0.27
Nodes (7): build(), sections(), Line, _rows(), Section, Statement, table_rows()

### Community 179 - "Community 179"
Cohesion: 0.32
Nodes (11): sale_quote_events, sale_quote_events_current, sale_quote_events_no_delete, sale_quote_events_no_update, sale_quote_revisions, sale_quote_revisions_no_delete, sale_quote_revisions_no_update, sale_quote_revisions_sequence (+3 more)

### Community 180 - "Community 180"
Cohesion: 0.21
Nodes (4): PostedReversal, ReversalError, reverse(), reversible()

### Community 181 - "Community 181"
Cohesion: 0.20
Nodes (6): _aligned(), _bp_text(), _change(), income(), previous_range(), sales_profit()

### Community 182 - "Community 182"
Cohesion: 0.21
Nodes (5): BasketPrice, financial_segments(), FinancialSegment, quote_amounts(), QuoteAmounts

### Community 183 - "Community 183"
Cohesion: 0.26
Nodes (7): account_names(), balances(), count(), EntryView, get_entry(), movements(), _where()

### Community 185 - "Community 185"
Cohesion: 0.17
Nodes (6): action_row(), activate_button(), danger_button(), deferred_button(), menu_button(), primary_button()

### Community 186 - "Community 186"
Cohesion: 0.24
Nodes (4): _money(), _qty(), RepairDialog, _today_edit()

### Community 196 - "Community 196"
Cohesion: 0.40
Nodes (7): address(), EmailConfig, EmailError, host_name(), render_template(), _single_line(), validate_config()

### Community 197 - "Community 197"
Cohesion: 0.24
Nodes (5): mobile(), national_id(), suggest_item_code(), tire_size(), ValidationError

### Community 198 - "Community 198"
Cohesion: 0.25
Nodes (4): apply(), BackfillError, Plan, plan()

### Community 199 - "Community 199"
Cohesion: 0.45
Nodes (9): _backend(), CredentialUnavailable, _current(), forget(), _password(), password_for_send(), _slot(), test_and_remember() (+1 more)

### Community 200 - "Community 200"
Cohesion: 0.24
Nodes (4): _context(), prepare(), QuotePreview, recipient()

### Community 201 - "Community 201"
Cohesion: 0.35
Nodes (8): _authorize(), _document(), installment_receipts(), prepare_receipt_preview(), receipt_recipient(), ReceiptDocument, ReceiptPreview, ReceiptRecipient

### Community 210 - "Community 210"
Cohesion: 0.36
Nodes (7): can_view(), channels(), Contact, _email_contacts(), _email_kinds(), history(), _history()

### Community 211 - "Community 211"
Cohesion: 0.29
Nodes (5): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units()

### Community 212 - "Community 212"
Cohesion: 0.31
Nodes (6): _best_complete(), cells_and_eligible(), decide(), _distribution(), _manual(), _suggestion()

### Community 213 - "Community 213"
Cohesion: 0.29
Nodes (5): Statement, statement(), StatementRow, summarize(), unassigned()

### Community 214 - "Community 214"
Cohesion: 0.20
Nodes (10): supplier_quote_lines, supplier_quote_lines_append_open, supplier_quote_lines_item, supplier_quote_lines_no_delete, supplier_quote_lines_no_update, supplier_quote_line_snapshot_consistent, supplier_quote_lines_append_open, supplier_quote_lines_no_delete (+2 more)

### Community 215 - "Community 215"
Cohesion: 0.29
Nodes (9): purchase_rfq_links, purchase_rfq_links_award, purchase_rfq_links_no_delete, purchase_rfq_links_no_update, purchase_rfq_links_valid, rfq_award_cancellations_not_received, rfq_awards_one_effective, rfq_revisions_blocked_by_award (+1 more)

### Community 216 - "Community 216"
Cohesion: 0.29
Nodes (4): build(), Row, Statement, table_rows()

### Community 217 - "Community 217"
Cohesion: 0.29
Nodes (5): award_table(), _discount(), offer_table(), request_table(), _terms()

### Community 218 - "Community 218"
Cohesion: 0.22
Nodes (4): create_party_from_search(), party_field(), phone_query(), QuickCustomerDialog

### Community 230 - "Community 230"
Cohesion: 0.28
Nodes (4): allocate(), check_payments(), Payment, SaleRuleError

### Community 231 - "Community 231"
Cohesion: 0.44
Nodes (8): active_interest_recognitions, interest_recognition_reversals, interest_recognition_reversals_no_delete, interest_recognition_reversals_no_update, interest_recognitions, interest_recognitions_no_delete, interest_recognitions_no_update, interest_recognitions_period

### Community 246 - "Community 246"
Cohesion: 0.36
Nodes (5): field(), Field, field_label(), kv_row(), ro_field()

### Community 247 - "Community 247"
Cohesion: 0.29
Nodes (3): _cannot_open(), _relaunch(), _startup_error()

### Community 248 - "Community 248"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 249 - "Community 249"
Cohesion: 0.50
Nodes (5): backups_dir(), data_dir(), db_path(), logs_dir(), looks_synced_or_network()

### Community 250 - "Community 250"
Cohesion: 0.32
Nodes (3): get_invoice(), InvoiceLine, InvoiceView

### Community 251 - "Community 251"
Cohesion: 0.43
Nodes (3): SaleLineIn, SellDialog, post()

### Community 252 - "Community 252"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 253 - "Community 253"
Cohesion: 0.36
Nodes (4): _render(), open_return_whatsapp(), return_table(), ReturnWhatsAppPreview

### Community 257 - "Community 257"
Cohesion: 0.25
Nodes (3): edit_matches(), apply(), MatchModel

### Community 259 - "Community 259"
Cohesion: 0.36
Nodes (3): add_table(), _summary_cell_text(), SummaryAdaptiveTable

### Community 262 - "Community 262"
Cohesion: 0.38
Nodes (3): hidden_columns(), leaks(), requires_cost()

### Community 263 - "Community 263"
Cohesion: 0.43
Nodes (3): events(), reconcile(), record_in_tx()

### Community 264 - "Community 264"
Cohesion: 0.48
Nodes (5): prepare(), Preview, Recipient, recipients(), _request()

### Community 268 - "Community 268"
Cohesion: 0.29
Nodes (4): edit_need(), show_feedback(), document_detail(), rtl_message_edit()

### Community 280 - "Community 280"
Cohesion: 0.33
Nodes (3): _selfcheck(), dispose(), wait_all()

### Community 282 - "Community 282"
Cohesion: 0.60
Nodes (5): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date

### Community 283 - "Community 283"
Cohesion: 0.40
Nodes (3): account_choices(), param_choices(), vat()

### Community 289 - "Community 289"
Cohesion: 0.70
Nodes (4): safe_counts, safe_counts_no_delete, safe_counts_no_update, safe_counts_one_per_date

### Community 290 - "Community 290"
Cohesion: 0.70
Nodes (4): customer_deposits, customer_deposits_no_delete, customer_deposits_no_update, idx_customer_deposits_customer

## Knowledge Gaps
- **153 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Modal` connect `Community 8` to `Community 256`, `Community 0`, `Community 2`, `Community 260`, `Community 5`, `Community 261`, `Community 11`, `Community 139`, `Community 268`, `Community 272`, `Community 273`, `Community 146`, `Community 275`, `Community 28`, `Community 29`, `Community 158`, `Community 162`, `Community 35`, `Community 293`, `Community 295`, `Community 296`, `Community 44`, `Community 59`, `Community 60`, `Community 193`, `Community 74`, `Community 204`, `Community 76`, `Community 77`, `Community 209`, `Community 83`, `Community 84`, `Community 221`, `Community 100`, `Community 232`, `Community 233`, `Community 236`, `Community 237`, `Community 244`, `Community 122`, `Community 123`, `Community 126`?**
  _High betweenness centrality (0.050) - this node is a cross-community bridge._
- **Are the 100 inferred relationships involving `WhatsAppError` (e.g. with `main()` and `configured_message()`) actually correct?**
  _`WhatsAppError` has 100 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.05800588078053996 - nodes in this community are weakly interconnected._
- **Why does `ListPage` connect `Community 138` to `Community 1`, `Community 2`, `Community 5`, `Community 11`, `Community 271`, `Community 19`, `Community 26`, `Community 284`, `Community 29`, `Community 285`, `Community 159`, `Community 73`, `Community 205`, `Community 222`, `Community 228`, `Community 101`, `Community 102`, `Community 235`, `Community 109`, `Community 238`, `Community 245`?**
  _High betweenness centrality (0.048) - this node is a cross-community bridge._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.05134575569358178 - nodes in this community are weakly interconnected._
- **Why does `RfqPage` connect `Community 29` to `Community 164`, `Community 7`, `Community 8`, `Community 72`, `Community 138`, `Community 75`, `Community 59`, `Community 295`, `Community 78`, `Community 274`, `Community 275`, `Community 86`, `Community 88`, `Community 123`, `Community 28`, `Community 126`, `Community 286`?**
  _High betweenness centrality (0.035) - this node is a cross-community bridge._
- **Should `Community 2` be split into smaller, more focused modules?**
  _Cohesion score 0.0525879917184265 - nodes in this community are weakly interconnected._