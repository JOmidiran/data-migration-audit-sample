-- Data quality checks for the customer master and open receivables.
--
-- Runs on SQLite. Helper functions (norm_country, norm_postcode, parse_date ...)
-- are registered from audit_lib.py, so the checks and the load use the same rules.
--
-- Tables: legacy_customers, legacy_items. One TEXT column per CSV field, plus
--   _row      line number in the source CSV
--   _hash     hash of the whole row
--   _copy_of  line number of the first identical row (NULL for the first one)
--   _ref      account reference, trimmed and upper-cased (indexed)
--   _doc      document number, trimmed (open items only, indexed)
--
-- Each check starts with a header line:
--   -- @check ID | severity | table | action | title | resolution | owner
-- action: exclude = left out of the load, block = held until someone decides,
--         fix = corrected automatically by the load rules, warn = loads, goes on the clean-up list.
-- Every check returns: _row, ref, field, value, detail.

-- one row per distinct customer record, with its matching keys
CREATE TEMP TABLE cust_keys AS
SELECT _row, _ref, clean_text(CUST_NAME) AS name, norm_name(CUST_NAME) AS nn,
       norm_postcode(POSTCODE, COUNTRY) AS pc, norm_vat(VAT_NO, COUNTRY) AS vat,
       COALESCE(NULLIF(UPPER(TRIM(CURRENCY)), ''), default_currency(COUNTRY)) AS cur
FROM legacy_customers WHERE _copy_of IS NULL;
CREATE INDEX temp.ix_keys_name ON cust_keys (nn, pc);
CREATE INDEX temp.ix_keys_vat ON cust_keys (vat);
CREATE INDEX temp.ix_keys_ref ON cust_keys (_ref);

-- open balance per account (duplicated rows and items dated after cut-off left out)
CREATE TEMP TABLE open_by_ref AS
SELECT _ref, COUNT(*) AS n, ROUND(SUM(parse_amount(OUTSTANDING)), 2) AS bal
FROM legacy_items
WHERE _copy_of IS NULL AND parse_amount(OUTSTANDING) <> 0
  AND (parse_date(INV_DATE) IS NULL OR parse_date(INV_DATE) <= :cutoff)
GROUP BY _ref;
CREATE UNIQUE INDEX temp.ix_open_ref ON open_by_ref (_ref);

-- ===================================================================== customers

-- @check C01 | Critical | customers | exclude | Exact duplicate rows in the extract | Extra copy removed automatically | Migration team
SELECT _row, ACCT_REF, 'whole row', ACCT_REF, 'Identical to line ' || _copy_of
FROM legacy_customers WHERE _copy_of IS NOT NULL;

-- @check C02 | Critical | customers | block | Account reference used by two different customers | Confirm which customer keeps the reference and renumber the other | Finance
SELECT c._row, c.ACCT_REF, 'ACCT_REF', c.ACCT_REF,
       'Reference shared with: ' || (SELECT GROUP_CONCAT(k.name, '; ') FROM cust_keys k
                                     WHERE k._ref = c._ref AND k._row <> c._row)
FROM legacy_customers c
WHERE c._copy_of IS NULL
  AND EXISTS (SELECT 1 FROM cust_keys k WHERE k._ref = c._ref AND k._row <> c._row);

-- @check C03 | Critical | customers | block | Customer name missing | Supply the trading name (check invoices or the VAT number) | Finance
SELECT _row, ACCT_REF, 'CUST_NAME', CUST_NAME, 'Name is mandatory in the target system'
FROM legacy_customers WHERE clean_text(CUST_NAME) = '';

-- @check C04 | High | customers | block | Probable duplicate customers (same name and postcode) | Confirm the surviving account; its partner's open items move onto it | Credit control
SELECT k._row, c.ACCT_REF, 'CUST_NAME', c.CUST_NAME,
       'Looks like ' || (SELECT GROUP_CONCAT(k2._ref || ' ' || k2.name, '; ') FROM cust_keys k2
                         WHERE k2.nn = k.nn AND k2.pc = k.pc AND k2._ref <> k._ref)
FROM cust_keys k JOIN legacy_customers c ON c._row = k._row
WHERE k.nn IS NOT NULL AND k.pc IS NOT NULL
  AND EXISTS (SELECT 1 FROM cust_keys k2 WHERE k2.nn = k.nn AND k2.pc = k.pc AND k2._ref <> k._ref);

-- @check C05 | High | customers | block | Country missing or not recognised | Confirm the country (the postcode usually makes it obvious) | Finance
SELECT _row, ACCT_REF, 'COUNTRY', COUNTRY,
       CASE WHEN TRIM(COALESCE(COUNTRY, '')) = '' THEN 'Blank' ELSE 'Not in country map' END
       || CASE WHEN norm_postcode(POSTCODE, 'GB') IS NOT NULL THEN '; postcode ' || TRIM(POSTCODE) || ' looks British' ELSE '' END
FROM legacy_customers WHERE norm_country(COUNTRY) IS NULL;

-- @check C06 | Info | customers | fix | Country written in a non-standard form | Mapped to the ISO code | Migration team
SELECT _row, ACCT_REF, 'COUNTRY', COUNTRY, 'Loads as ' || norm_country(COUNTRY)
FROM legacy_customers WHERE norm_country(COUNTRY) IS NOT NULL AND TRIM(COUNTRY) <> norm_country(COUNTRY);

-- @check C07 | Low | customers | fix | Postcode needs reformatting | Reformatted automatically | Migration team
SELECT _row, ACCT_REF, 'POSTCODE', POSTCODE,
       'Loads as ' || norm_postcode(POSTCODE, COUNTRY)
       || CASE WHEN LENGTH(REPLACE(TRIM(POSTCODE), ' ', '')) = 4 AND norm_country(COUNTRY) IN ('FR', 'DE')
               THEN ' (leading zero lost, usually after opening the file in Excel)' ELSE '' END
FROM legacy_customers
WHERE norm_postcode(POSTCODE, COUNTRY) IS NOT NULL AND POSTCODE <> norm_postcode(POSTCODE, COUNTRY);

-- @check C08 | Medium | customers | warn | Postcode missing or invalid | Invalid values load as provided, placeholders load blank; correct in the new system | Credit control
SELECT _row, ACCT_REF, 'POSTCODE', POSTCODE,
       CASE WHEN TRIM(COALESCE(POSTCODE, '')) = '' THEN 'Blank'
            WHEN postcode_for_load(POSTCODE, COUNTRY) = '' THEN 'Placeholder, loads blank'
            ELSE 'Not a valid ' || norm_country(COUNTRY) || ' postcode' END
FROM legacy_customers WHERE norm_country(COUNTRY) IS NOT NULL AND norm_postcode(POSTCODE, COUNTRY) IS NULL;

-- @check C09 | Low | customers | warn | E-mail missing | Add an invoice e-mail address after go-live | Credit control
SELECT _row, ACCT_REF, 'EMAIL', EMAIL, 'No address to send invoices to'
FROM legacy_customers WHERE TRIM(COALESCE(EMAIL, '')) = '';

-- @check C10 | Medium | customers | warn | E-mail address invalid | Loads blank; supply the correct address | Credit control
SELECT _row, ACCT_REF, 'EMAIL', EMAIL, 'Not a valid e-mail address'
FROM legacy_customers WHERE TRIM(COALESCE(EMAIL, '')) <> '' AND norm_email(EMAIL) IS NULL;

-- @check C11 | Info | customers | fix | E-mail case or spacing normalised | Trimmed and lower-cased | Migration team
SELECT _row, ACCT_REF, 'EMAIL', EMAIL, 'Loads as ' || norm_email(EMAIL)
FROM legacy_customers WHERE norm_email(EMAIL) IS NOT NULL AND EMAIL <> norm_email(EMAIL);

-- @check C12 | Low | customers | fix | VAT field holds a placeholder | Cleared (N/A, TBC, '-' are not VAT numbers) | Migration team
SELECT _row, ACCT_REF, 'VAT_NO', VAT_NO, 'Loads blank'
FROM legacy_customers WHERE TRIM(COALESCE(VAT_NO, '')) <> '' AND norm_vat(VAT_NO, COUNTRY) = '';

-- @check C13 | Low | customers | fix | VAT number reformatted | Spaces removed and country prefix added | Migration team
SELECT _row, ACCT_REF, 'VAT_NO', VAT_NO, 'Loads as ' || norm_vat(VAT_NO, COUNTRY)
FROM legacy_customers WHERE norm_vat(VAT_NO, COUNTRY) <> '' AND VAT_NO <> norm_vat(VAT_NO, COUNTRY);

-- @check C14 | Medium | customers | warn | VAT number in an invalid format | Loads blank; supply the correct number | Finance
SELECT _row, ACCT_REF, 'VAT_NO', VAT_NO, 'Wrong length or prefix for a VAT number'
FROM legacy_customers WHERE norm_vat(VAT_NO, COUNTRY) IS NULL;

-- @check C15 | High | customers | block | Payment terms not in the target code list | Map to an existing code or approve a new one | Finance
SELECT _row, ACCT_REF, 'TERMS', TERMS, 'No mapping for this value'
FROM legacy_customers WHERE norm_terms(TERMS) IS NULL;

-- @check C16 | Info | customers | fix | Payment terms mapped to the target code | Mapped via payment_terms_map.csv | Migration team
SELECT _row, ACCT_REF, 'TERMS', TERMS, 'Loads as ' || norm_terms(TERMS)
FROM legacy_customers WHERE norm_terms(TERMS) IS NOT NULL AND TERMS <> norm_terms(TERMS);

-- @check C17 | Medium | customers | block | Negative credit limit | Confirm the intended limit | Credit control
SELECT _row, ACCT_REF, 'CREDIT_LIM', CREDIT_LIM, 'A credit limit cannot be negative'
FROM legacy_customers WHERE parse_amount(CREDIT_LIM) < 0;

-- @check C18 | Low | customers | warn | Credit limit blank or not a number | Loads as 0 (no limit); confirm | Credit control
SELECT _row, ACCT_REF, 'CREDIT_LIM', CREDIT_LIM, 'No usable value'
FROM legacy_customers WHERE parse_amount(CREDIT_LIM) IS NULL;

-- @check C19 | Low | customers | warn | Phone number not usable | Loads blank; supply the number | Credit control
SELECT _row, ACCT_REF, 'TEL', TEL, 'Too short, placeholder or wrong country'
FROM legacy_customers WHERE norm_country(COUNTRY) IS NOT NULL AND TRIM(COALESCE(TEL, '')) <> ''
  AND norm_phone(TEL, COUNTRY) IS NULL;

-- @check C20 | Info | customers | fix | Phone converted to international format | Converted automatically | Migration team
SELECT _row, ACCT_REF, 'TEL', TEL, 'Loads as ' || norm_phone(TEL, COUNTRY)
FROM legacy_customers WHERE norm_phone(TEL, COUNTRY) IS NOT NULL AND TEL <> norm_phone(TEL, COUNTRY);

-- @check C21 | Low | customers | fix | Leading, trailing or double spaces | Trimmed automatically | Migration team
SELECT _row, ACCT_REF,
       CASE WHEN has_ws_issue(CUST_NAME) THEN 'CUST_NAME' WHEN has_ws_issue(ADDR1) THEN 'ADDR1'
            WHEN has_ws_issue(ADDR2) THEN 'ADDR2' ELSE 'TOWN' END,
       '"' || CASE WHEN has_ws_issue(CUST_NAME) THEN CUST_NAME WHEN has_ws_issue(ADDR1) THEN ADDR1
                   WHEN has_ws_issue(ADDR2) THEN ADDR2 ELSE TOWN END || '"',
       'Extra spaces removed'
FROM legacy_customers
WHERE has_ws_issue(CUST_NAME) OR has_ws_issue(ADDR1) OR has_ws_issue(ADDR2) OR has_ws_issue(TOWN);

-- @check C22 | Low | customers | fix | Currency blank | Set from the country | Migration team
SELECT _row, ACCT_REF, 'CURRENCY', CURRENCY, 'Set to ' || COALESCE(default_currency(COUNTRY), '(unknown: country missing)')
FROM legacy_customers WHERE TRIM(COALESCE(CURRENCY, '')) = '';

-- @check C23 | Medium | customers | warn | Possible character encoding damage | Correct the name, or re-extract the file as UTF-8 | Migration team
SELECT _row, ACCT_REF, 'CUST_NAME', CUST_NAME, 'Accented characters look garbled'
FROM legacy_customers WHERE has_mojibake(CUST_NAME) OR has_mojibake(ADDR1) OR has_mojibake(TOWN);

-- @check C24 | Low | customers | warn | Last transaction date unreadable | Dormancy rule cannot be applied, so the account stays in scope | Migration team
SELECT _row, ACCT_REF, 'LAST_TXN', LAST_TXN, 'Not a valid date'
FROM legacy_customers WHERE parse_date(LAST_TXN) IS NULL;

-- @check C25 | Info | customers | exclude | Dormant closed account (no activity for 3 years, no balance) | Recommended for the archive, not the new system; sign off the list | Finance
SELECT c._row, c.ACCT_REF, 'STATUS', c.STATUS, 'Closed; last transaction ' || parse_date(c.LAST_TXN)
FROM legacy_customers c
WHERE UPPER(TRIM(c.STATUS)) = 'C' AND parse_date(c.LAST_TXN) < date(:cutoff, '-3 years')
  AND NOT EXISTS (SELECT 1 FROM open_by_ref o WHERE o._ref = c._ref);

-- @check C26 | High | customers | block | Closed account with an open balance | Reopen the account, or clear the balance before cut-off | Credit control
SELECT c._row, c.ACCT_REF, 'STATUS', c.STATUS, 'Closed but holds ' || o.n || ' open item(s), net ' || printf('%.2f', o.bal)
FROM legacy_customers c JOIN open_by_ref o ON o._ref = c._ref
WHERE UPPER(TRIM(c.STATUS)) = 'C';

-- @check C27 | Medium | customers | warn | VAT number shared with a differently named account | Check whether it is a group company, a branch or a duplicate the name match missed | Finance
SELECT k._row, c.ACCT_REF, 'VAT_NO', c.VAT_NO,
       'Also on ' || (SELECT GROUP_CONCAT(k2._ref || ' ' || k2.name, '; ') FROM cust_keys k2
                      WHERE k2.vat = k.vat AND k2._ref <> k._ref AND COALESCE(k2.nn, '') <> COALESCE(k.nn, ''))
FROM cust_keys k JOIN legacy_customers c ON c._row = k._row
WHERE k.vat <> ''
  AND EXISTS (SELECT 1 FROM cust_keys k2 WHERE k2.vat = k.vat AND k2._ref <> k._ref
              AND COALESCE(k2.nn, '') <> COALESCE(k.nn, ''));

-- @check C28 | Medium | customers | warn | GB VAT number fails the check-digit test | Loads as recorded; verify the number with the customer | Finance
SELECT _row, ACCT_REF, 'VAT_NO', VAT_NO, 'Right format, but the last two digits do not match: probably mistyped'
FROM legacy_customers WHERE gb_vat_check(norm_vat(VAT_NO, COUNTRY)) = 0;

-- @check C29 | Medium | customers | block | Value longer than the target field allows | Shorten it (the load would reject or cut it off) | Credit control
SELECT _row, ACCT_REF, f.field, f.value,
       LENGTH(f.value) || ' characters; the target allows ' || target_length(f.field)
FROM (
  SELECT _row, ACCT_REF, 'CUST_NAME' AS field, clean_text(CUST_NAME) AS value FROM legacy_customers
  UNION ALL SELECT _row, ACCT_REF, 'ADDR1', clean_text(ADDR1) FROM legacy_customers
  UNION ALL SELECT _row, ACCT_REF, 'ADDR2', clean_text(ADDR2) FROM legacy_customers
  UNION ALL SELECT _row, ACCT_REF, 'TOWN', clean_text(TOWN) FROM legacy_customers
) f
WHERE LENGTH(f.value) > target_length(f.field);

-- @check C30 | Info | customers | fix | Credit limit converted to local currency | Converted at the cut-off rate in exchange_rates.csv | Migration team
SELECT c._row, c.ACCT_REF, 'CREDIT_LIM', c.CREDIT_LIM,
       k.cur || ' limit; loads as ' || printf('%.2f', parse_amount(c.CREDIT_LIM) * rate_to_lcy(k.cur)) || ' in local currency'
FROM legacy_customers c JOIN cust_keys k ON k._row = c._row
WHERE parse_amount(c.CREDIT_LIM) > 0 AND rate_to_lcy(k.cur) IS NOT NULL;

-- @check C31 | High | customers | block | No exchange rate for the account currency | Add the cut-off rate to exchange_rates.csv | Finance
SELECT c._row, c.ACCT_REF, 'CURRENCY', c.CURRENCY, 'Credit limit cannot be converted to local currency'
FROM legacy_customers c JOIN cust_keys k ON k._row = c._row
WHERE k.cur IS NOT NULL AND k.cur <> :lcy AND rate_to_lcy(k.cur) IS NULL AND parse_amount(c.CREDIT_LIM) > 0;

-- ===================================================================== open items

-- @check I01 | Critical | items | exclude | Exact duplicate rows in the extract | Extra copy removed automatically | Migration team
SELECT _row, INV_NO, 'whole row', INV_NO, 'Identical to line ' || _copy_of
FROM legacy_items WHERE _copy_of IS NOT NULL;

-- @check I02 | Critical | items | block | Document number used for two different documents | Confirm the correct number for each document | Finance
SELECT i._row, i.INV_NO, 'INV_NO', i.INV_NO,
       'Also used on ' || (SELECT GROUP_CONCAT(d.ACCT_REF || ' ' || d.OUTSTANDING, '; ') FROM legacy_items d
                           WHERE d._doc = i._doc AND d._hash <> i._hash)
FROM legacy_items i
WHERE EXISTS (SELECT 1 FROM legacy_items d WHERE d._doc = i._doc AND d._hash <> i._hash);

-- @check I03 | Critical | items | block | Open item for a customer that is not in the extract | Find the customer (deleted or renamed account) or write the item off | Credit control
SELECT i._row, i.INV_NO, 'ACCT_REF', i.ACCT_REF, 'No customer ' || i._ref || ' in customers.csv; open ' || i.OUTSTANDING
FROM legacy_items i WHERE NOT EXISTS (SELECT 1 FROM legacy_customers c WHERE c._ref = i._ref);

-- @check I04 | High | items | block | Document or due date unreadable | Supply the correct date | Finance
SELECT _row, INV_NO, CASE WHEN parse_date(INV_DATE) IS NULL THEN 'INV_DATE' ELSE 'DUE_DATE' END,
       CASE WHEN parse_date(INV_DATE) IS NULL THEN INV_DATE ELSE DUE_DATE END, 'Not a valid date'
FROM legacy_items WHERE parse_date(INV_DATE) IS NULL OR parse_date(DUE_DATE) IS NULL;

-- @check I05 | High | items | block | Due date before the document date | Confirm the due date (ageing and reminders depend on it) | Credit control
SELECT _row, INV_NO, 'DUE_DATE', DUE_DATE, 'Document dated ' || INV_DATE
FROM legacy_items WHERE parse_date(DUE_DATE) < parse_date(INV_DATE);

-- @check I06 | High | items | block | Open amount larger than the original invoice | Check for a posting error before load | Finance
SELECT _row, INV_NO, 'OUTSTANDING', OUTSTANDING, 'Original invoice ' || GROSS
FROM legacy_items WHERE UPPER(TRIM(TYPE)) = 'INV' AND parse_amount(OUTSTANDING) > parse_amount(GROSS);

-- @check I07 | Medium | items | block | Negative balance on an invoice | Usually unallocated cash or a credit posted as an invoice; confirm | Credit control
SELECT _row, INV_NO, 'OUTSTANDING', OUTSTANDING, 'Invoice with a credit balance'
FROM legacy_items WHERE UPPER(TRIM(TYPE)) = 'INV' AND parse_amount(OUTSTANDING) < 0;

-- @check I08 | Medium | items | warn | Currency differs from the customer's currency | Loads as recorded; confirm it is intended | Finance
SELECT i._row, i.INV_NO, 'CURRENCY', i.CURRENCY, 'Customer ' || i._ref || ' is set up in ' || k.cur
FROM legacy_items i
JOIN (SELECT _ref, MIN(cur) AS cur FROM cust_keys GROUP BY _ref) k ON k._ref = i._ref
WHERE UPPER(TRIM(i.CURRENCY)) <> k.cur;

-- @check I09 | Medium | items | warn | Open for more than 12 months at cut-off | Review for write-off before carrying it into the new system | Credit control
SELECT _row, INV_NO, 'INV_DATE', INV_DATE, 'Open ' || OUTSTANDING || ' since ' || parse_date(INV_DATE)
FROM legacy_items WHERE parse_date(INV_DATE) < date(:cutoff, '-12 months') AND parse_amount(OUTSTANDING) <> 0;

-- @check I10 | Low | items | exclude | Fully paid item in the open items extract | Left out of the load (nothing to migrate) | Migration team
SELECT _row, INV_NO, 'OUTSTANDING', OUTSTANDING, 'Zero balance'
FROM legacy_items WHERE parse_amount(OUTSTANDING) = 0;

-- @check I11 | Info | items | fix | Amount stored as text with separators | Converted to a number | Migration team
SELECT _row, INV_NO, 'OUTSTANDING', OUTSTANDING, 'Loads as ' || printf('%.2f', parse_amount(OUTSTANDING))
FROM legacy_items
WHERE parse_amount(OUTSTANDING) IS NOT NULL AND TRIM(OUTSTANDING) <> printf('%.2f', parse_amount(OUTSTANDING));

-- @check I12 | Critical | items | block | Amount unreadable | Supply the amount (the balance cannot be reconciled without it) | Finance
SELECT _row, INV_NO, CASE WHEN parse_amount(OUTSTANDING) IS NULL THEN 'OUTSTANDING' ELSE 'GROSS' END,
       CASE WHEN parse_amount(OUTSTANDING) IS NULL THEN OUTSTANDING ELSE GROSS END, 'Not a number'
FROM legacy_items WHERE parse_amount(OUTSTANDING) IS NULL OR parse_amount(GROSS) IS NULL;

-- @check I13 | High | items | exclude | Document dated after the cut-off | Not part of the opening balance; it is entered in the new system as normal business | Finance
SELECT _row, INV_NO, 'INV_DATE', INV_DATE, 'Dated ' || parse_date(INV_DATE) || ', after cut-off; open ' || OUTSTANDING
FROM legacy_items WHERE parse_date(INV_DATE) > :cutoff
