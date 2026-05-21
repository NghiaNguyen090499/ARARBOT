/*
 * Google Apps Script Web App for the master workbook.
 *
 * Supported actions:
 * - upsert:   { action, phone, customer_id, row, headers? }
 * - sync_all: { action, headers, rows, sheet_name? }
 *
 * Key behavior:
 * - Prefer matching by customer_id extracted from payload.
 * - Fallback to normalized phone when customer_id is missing.
 * - If duplicate rows are found, keep one row and delete the rest.
 */

const MASTER_SHEET_CONFIG = Object.freeze({
  sheetName: 'KhachHang',
  compactSheetPrefix: 'TheoDoiNhanh',
  statusHeaderName: 'Trạng thái',
  statusOptions: ['Chưa liên hệ', 'Đã liên hệ', 'Đã báo giá'],
  headerBackground: '#1d4ed8',
  headerFontColor: '#ffffff',
  bodyFontColor: '#0f172a',
  tabColor: '#1d4ed8',
  lockWaitMs: 5000,
  headerRowHeight: 34,
  frozenRows: 1,
  frozenColumns: 3,
  nameColumnIndex: 2,
  phoneColumnIndex: 3,
  customerIdPattern: /\/sales\/customer\/([0-9a-fA-F-]{36})\/?/,
});

const MASTER_DEFAULT_HEADERS = Object.freeze([
  'Thời điểm gần nhất',
  'Họ tên',
  'SĐT',
  'Địa chỉ',
  'Nguồn',
  'Cửa hàng',
  'SP quan tâm mới nhất',
  'Cấu hình mong muốn',
  'Dung lượng mong muốn',
  'Budget min',
  'Budget max',
  'Nhu cầu mới nhất',
  'Lịch sử nhu cầu',
  'Chi tiết nhu cầu mới nhất',
  'Lịch sử chi tiết nhu cầu',
  'Tổng chi tiêu',
  'Ngày tạo',
  'Ghi chú',
  'Dung lượng',
  'Ngân sách theo sản phẩm',
  'Màn hình',
  'Chip',
  'RAM',
  'ROM',
  'Camera sau',
  'Camera trước',
]);

function doGet() {
  const spreadsheet = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = spreadsheet.getSheetByName(MASTER_SHEET_CONFIG.sheetName);

  return jsonResponse_({
    ok: true,
    service: 'master-workbook',
    spreadsheetName: spreadsheet.getName(),
    spreadsheetUrl: spreadsheet.getUrl(),
    sheetName: sheet ? sheet.getName() : MASTER_SHEET_CONFIG.sheetName,
    rows: sheet ? Math.max(sheet.getLastRow() - 1, 0) : 0,
    timestamp: new Date().toISOString(),
  });
}

function doPost(e) {
  let payload;

  try {
    payload = parsePayload_(e);
  } catch (error) {
    return jsonResponse_({
      ok: false,
      error: 'Invalid JSON payload',
      detail: String(error && error.message ? error.message : error),
    });
  }

  if (!payload || !payload.action) {
    return jsonResponse_({
      ok: false,
      error: 'Unsupported action',
      action: payload && payload.action ? payload.action : '',
    });
  }

  const lock = LockService.getScriptLock();

  try {
    lock.waitLock(MASTER_SHEET_CONFIG.lockWaitMs);

    if (payload.action === 'upsert') {
      return jsonResponse_(upsertCustomer_(payload));
    }

    if (payload.action === 'sync_all') {
      return jsonResponse_(syncAllCustomers_(payload));
    }

    return jsonResponse_({
      ok: false,
      error: 'Unsupported action',
      action: payload.action,
    });
  } catch (error) {
    return jsonResponse_({
      ok: false,
      error: String(error && error.message ? error.message : error),
      stack: error && error.stack ? String(error.stack) : '',
    });
  } finally {
    try {
      lock.releaseLock();
    } catch (releaseError) {
      // Ignore release errors.
    }
  }
}

function upsertCustomer_(payload) {
  const spreadsheet = SpreadsheetApp.getActiveSpreadsheet();
  const sheetName = sanitizeSheetName_(payload.sheet_name || MASTER_SHEET_CONFIG.sheetName);
  const sheet = ensureSheet_(spreadsheet, sheetName);
  const headers = resolveHeaders_(sheet, payload.headers, (payload.row || []).length);
  const row = normalizeRow_(payload.row, headers.length);
  const customerId = sanitizeCustomerId_(payload.customer_id || extractCustomerIdFromRow_(row));
  const phone = normalizePhone_(payload.phone || readPhoneFromRow_(row));
  const matchingRows = findMatchingRows_(sheet, customerId, phone);
  const preservedStatus = readPreservedManualStatus_(sheet, headers, matchingRows);

  let targetRow;
  let removedRows = [];
  if (matchingRows.length) {
    if (matchingRows[0] === 2) {
      targetRow = 2;
      removedRows = matchingRows.slice(1);
    } else {
      deleteRowsDescending_(sheet, matchingRows);
      if (sheet.getLastRow() >= 2) {
        sheet.insertRowsBefore(2, 1);
      }
      targetRow = 2;
      removedRows = matchingRows.slice();
    }
  } else {
    if (sheet.getLastRow() >= 2) {
      sheet.insertRowsBefore(2, 1);
    }
    targetRow = 2;
  }

  applyPreservedManualStatusToRow_(row, headers, preservedStatus);
  writeRow_(sheet, targetRow, row, headers.length);
  if (removedRows.length) {
    deleteRowsDescending_(sheet, removedRows);
  }

  const removedFromOtherCompactSheets = removeMatchingRowsFromOtherCompactDailySheets_(
    spreadsheet,
    sheetName,
    customerId,
    phone
  );

  styleWrittenSheet_(sheet, headers, sheet.getLastRow());
  reorderManagedSheets_(spreadsheet);

  return {
    ok: true,
    action: 'upsert',
    sheetName: sheet.getName(),
    rowNumber: targetRow,
    customer_id: customerId,
    phone: phone,
    dedupedRows: removedRows.length,
    removedFromOtherCompactSheets: removedFromOtherCompactSheets,
  };
}

function syncAllCustomers_(payload) {
  const spreadsheet = SpreadsheetApp.getActiveSpreadsheet();
  const sheetName = sanitizeSheetName_(payload.sheet_name || MASTER_SHEET_CONFIG.sheetName);
  const sheet = ensureSheet_(spreadsheet, sheetName);
  const headers = normalizeHeaders_(payload.headers);
  const rows = normalizeRows_(payload.rows, headers.length);

  if (!headers.length) {
    throw new Error('Payload headers is empty');
  }

  applyPreservedManualStatuses_(sheet, sheetName, headers, rows);
  resetSheetBeforeWrite_(sheet);
  const values = [headers].concat(rows);
  sheet.getRange(1, 1, values.length, headers.length).setValues(values);
  styleWrittenSheet_(sheet, headers, values.length);
  reorderManagedSheets_(spreadsheet);

  return {
    ok: true,
    action: 'sync_all',
    sheetName: sheet.getName(),
    rows: rows.length,
    lastRow: sheet.getLastRow(),
    lastColumn: headers.length,
  };
}

function ensureSheet_(spreadsheet, sheetName) {
  let sheet = spreadsheet.getSheetByName(sheetName);
  if (!sheet) {
    sheet = spreadsheet.insertSheet(sheetName);
  }
  if (MASTER_SHEET_CONFIG.tabColor) {
    sheet.setTabColor(MASTER_SHEET_CONFIG.tabColor);
  }
  return sheet;
}

function resolveHeaders_(sheet, providedHeaders, rowLength) {
  let headers = normalizeHeaders_(providedHeaders);
  if (!headers.length) {
    headers = readHeaders_(sheet);
  }
  if (!headers.length) {
    headers = MASTER_DEFAULT_HEADERS.slice();
  }
  while (headers.length < rowLength) {
    headers.push('Column ' + String(headers.length + 1));
  }
  ensureHeadersWritten_(sheet, headers);
  return headers;
}

function ensureHeadersWritten_(sheet, headers) {
  const existingHeaders = readHeaders_(sheet);
  if (existingHeaders.length === headers.length && existingHeaders.join('\u0001') === headers.join('\u0001')) {
    return;
  }
  sheet.getRange(1, 1, 1, headers.length).setValues([headers]);
  styleWrittenSheet_(sheet, headers, Math.max(sheet.getLastRow(), 1));
}

function readHeaders_(sheet) {
  if (sheet.getLastRow() < 1 || sheet.getLastColumn() < 1) {
    return [];
  }
  return sheet.getRange(1, 1, 1, sheet.getLastColumn()).getDisplayValues()[0].filter(function (value) {
    return String(value || '').trim() !== '';
  });
}

function findMatchingRows_(sheet, customerId, phone) {
  const lastRow = sheet.getLastRow();
  const lastColumn = sheet.getLastColumn();
  if (lastRow < 2 || lastColumn < MASTER_SHEET_CONFIG.phoneColumnIndex) {
    return [];
  }

  const range = sheet.getRange(2, 1, lastRow - 1, lastColumn);
  const values = range.getDisplayValues();
  const formulas = range.getFormulas();
  const matches = [];
  const seen = {};

  values.forEach(function (rowValues, index) {
    const rowNumber = index + 2;
    const nameFormula = formulas[index][MASTER_SHEET_CONFIG.nameColumnIndex - 1] || rowValues[MASTER_SHEET_CONFIG.nameColumnIndex - 1];
    const rowCustomerId = sanitizeCustomerId_(extractCustomerIdFromFormula_(nameFormula));
    const rowPhone = normalizePhone_(rowValues[MASTER_SHEET_CONFIG.phoneColumnIndex - 1]);

    if (customerId && rowCustomerId && rowCustomerId === customerId) {
      if (!seen[rowNumber]) {
        matches.push(rowNumber);
        seen[rowNumber] = true;
      }
      return;
    }

    if (phone && rowPhone && rowPhone === phone && !seen[rowNumber]) {
      matches.push(rowNumber);
      seen[rowNumber] = true;
    }
  });

  return matches;
}

function writeRow_(sheet, rowNumber, row, headerWidth) {
  const normalizedRow = normalizeRow_(row, headerWidth);
  sheet.getRange(rowNumber, 1, 1, headerWidth).setValues([normalizedRow]);
}

function deleteRowsDescending_(sheet, rowNumbers) {
  rowNumbers
    .slice()
    .sort(function (a, b) {
      return b - a;
    })
    .forEach(function (rowNumber) {
      if (rowNumber > 1 && rowNumber <= sheet.getLastRow()) {
        sheet.deleteRow(rowNumber);
      }
    });
}

function isCompactDailySheetName_(sheetName) {
  return parseCompactSheetDate_(sheetName) !== null;
}

function removeMatchingRowsFromOtherCompactDailySheets_(spreadsheet, currentSheetName, customerId, phone) {
  if (!isCompactDailySheetName_(currentSheetName)) {
    return [];
  }

  const removed = [];
  spreadsheet.getSheets().forEach(function (sheet) {
    const sheetName = sheet.getName();
    if (sheetName === currentSheetName || !isCompactDailySheetName_(sheetName)) {
      return;
    }

    const matchingRows = findMatchingRows_(sheet, customerId, phone);
    if (!matchingRows.length) {
      return;
    }

    deleteRowsDescending_(sheet, matchingRows);
    removed.push({
      sheetName: sheetName,
      rows: matchingRows.length,
    });
  });
  return removed;
}

function resetSheetBeforeWrite_(sheet) {
  const filter = sheet.getFilter();
  if (filter) {
    filter.remove();
  }

  sheet.getBandings().forEach(function (banding) {
    banding.remove();
  });

  sheet.setConditionalFormatRules([]);
  sheet.clear();
}

function styleWrittenSheet_(sheet, headers, rowCount) {
  const safeRowCount = Math.max(rowCount, 1);
  const safeColumnCount = Math.max((headers || []).length, 1);
  const fullRange = sheet.getRange(1, 1, safeRowCount, safeColumnCount);
  const headerRange = sheet.getRange(1, 1, 1, safeColumnCount);

  fullRange
    .setFontFamily('Arial')
    .setFontColor(MASTER_SHEET_CONFIG.bodyFontColor)
    .setWrapStrategy(SpreadsheetApp.WrapStrategy.WRAP);

  headerRange
    .setBackground(MASTER_SHEET_CONFIG.headerBackground)
    .setFontColor(MASTER_SHEET_CONFIG.headerFontColor)
    .setFontWeight('bold')
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle');

  sheet.setFrozenRows(MASTER_SHEET_CONFIG.frozenRows);
  sheet.setFrozenColumns(MASTER_SHEET_CONFIG.frozenColumns);
  sheet.setRowHeight(1, MASTER_SHEET_CONFIG.headerRowHeight);
  sheet.autoResizeColumns(1, safeColumnCount);

  if (safeRowCount > 1) {
    sheet.getRange(2, 1, safeRowCount - 1, safeColumnCount).setVerticalAlignment('top');
  }

  applyStatusDropdown_(sheet, headers, safeRowCount);
}

function parsePayload_(e) {
  const raw = e && e.postData ? e.postData.contents : '';
  if (!raw) {
    return {};
  }
  return JSON.parse(raw);
}

function jsonResponse_(payload) {
  return ContentService.createTextOutput(JSON.stringify(payload)).setMimeType(
    ContentService.MimeType.JSON
  );
}

function normalizeHeaders_(headers) {
  return (headers || [])
    .map(function (value) {
      return String(value || '').trim();
    })
    .filter(function (value) {
      return value !== '';
    });
}

function normalizeRows_(rows, headerWidth) {
  return (rows || []).map(function (row) {
    return normalizeRow_(row, headerWidth);
  });
}

function normalizeRow_(row, headerWidth) {
  const targetWidth = Math.max(Number(headerWidth) || 0, 0);
  const normalized = [];
  for (let index = 0; index < targetWidth; index += 1) {
    normalized.push(index < (row || []).length ? row[index] : '');
  }
  return normalized;
}

function readPhoneFromRow_(row) {
  return (row || [])[MASTER_SHEET_CONFIG.phoneColumnIndex - 1] || '';
}

function extractCustomerIdFromRow_(row) {
  return extractCustomerIdFromFormula_((row || [])[MASTER_SHEET_CONFIG.nameColumnIndex - 1] || '');
}

function extractCustomerIdFromFormula_(value) {
  const raw = String(value || '').trim();
  if (!raw) {
    return '';
  }
  const match = raw.match(MASTER_SHEET_CONFIG.customerIdPattern);
  return match ? String(match[1] || '').toLowerCase() : '';
}

function sanitizeCustomerId_(customerId) {
  const raw = String(customerId || '').trim().toLowerCase();
  return /^[0-9a-f-]{36}$/.test(raw) ? raw : '';
}

function normalizePhone_(phone) {
  const digits = String(phone || '').replace(/\D/g, '');
  if (!digits) {
    return '';
  }
  if (digits.indexOf('84') === 0 && digits.length === 11) {
    return '0' + digits.slice(2);
  }
  if (digits.length === 9) {
    return '0' + digits;
  }
  return digits;
}

function sanitizeSheetName_(sheetName) {
  const raw = String(sheetName || MASTER_SHEET_CONFIG.sheetName).trim();
  if (!raw) {
    return MASTER_SHEET_CONFIG.sheetName;
  }
  return raw.replace(/[\[\]\*\?\/\\:]/g, '_').slice(0, 100);
}

function parseCompactSheetDate_(sheetName) {
  const raw = String(sheetName || '').trim();
  const prefix = MASTER_SHEET_CONFIG.compactSheetPrefix + '_';
  if (raw.indexOf(prefix) !== 0) {
    return null;
  }

  const match = raw.slice(prefix.length).match(/^(\d{4})_(\d{2})_(\d{2})$/);
  if (!match) {
    return null;
  }

  return {
    year: Number(match[1]),
    month: Number(match[2]),
    day: Number(match[3]),
  };
}

function compareCompactSheetNamesDesc_(leftName, rightName) {
  const leftDate = parseCompactSheetDate_(leftName);
  const rightDate = parseCompactSheetDate_(rightName);

  if (!leftDate && !rightDate) {
    return String(leftName || '').localeCompare(String(rightName || ''));
  }
  if (!leftDate) {
    return 1;
  }
  if (!rightDate) {
    return -1;
  }

  const leftKey = [
    String(leftDate.year).padStart(4, '0'),
    String(leftDate.month).padStart(2, '0'),
    String(leftDate.day).padStart(2, '0'),
  ].join('_');
  const rightKey = [
    String(rightDate.year).padStart(4, '0'),
    String(rightDate.month).padStart(2, '0'),
    String(rightDate.day).padStart(2, '0'),
  ].join('_');

  if (leftKey === rightKey) {
    return 0;
  }
  return leftKey < rightKey ? 1 : -1;
}

function reorderManagedSheets_(spreadsheet) {
  const sheets = spreadsheet.getSheets();
  const compactDailySheetNames = [];
  const otherSheetNames = [];
  const seen = {};

  sheets.forEach(function (sheet) {
    const sheetName = sheet.getName();
    if (seen[sheetName]) {
      return;
    }
    seen[sheetName] = true;

    if (
      sheetName === MASTER_SHEET_CONFIG.sheetName ||
      sheetName === MASTER_SHEET_CONFIG.compactSheetPrefix
    ) {
      return;
    }

    if (parseCompactSheetDate_(sheetName)) {
      compactDailySheetNames.push(sheetName);
      return;
    }

    otherSheetNames.push(sheetName);
  });

  compactDailySheetNames.sort(compareCompactSheetNamesDesc_);

  const desiredOrder = []
    .concat(
      [MASTER_SHEET_CONFIG.sheetName, MASTER_SHEET_CONFIG.compactSheetPrefix].filter(function (sheetName) {
        return seen[sheetName];
      })
    )
    .concat(compactDailySheetNames)
    .concat(otherSheetNames);

  desiredOrder.forEach(function (sheetName, index) {
    const sheet = spreadsheet.getSheetByName(sheetName);
    if (!sheet || sheet.getIndex() === index + 1) {
      return;
    }
    spreadsheet.setActiveSheet(sheet, false);
    spreadsheet.moveActiveSheet(index + 1);
  });
}

function getHeaderIndex_(headers, targetHeader) {
  const target = String(targetHeader || '').trim();
  if (!target) {
    return -1;
  }
  return (headers || []).findIndex(function (header) {
    return String(header || '').trim() === target;
  });
}

function isCompactTrackingSheet_(sheetName, headers) {
  const rawName = String(sheetName || '').trim();
  return (
    rawName.indexOf(MASTER_SHEET_CONFIG.compactSheetPrefix) === 0 &&
    getHeaderIndex_(headers, MASTER_SHEET_CONFIG.statusHeaderName) !== -1
  );
}

function readPreservedManualStatus_(sheet, headers, rowNumbers) {
  const statusColumnIndex = getHeaderIndex_(headers, MASTER_SHEET_CONFIG.statusHeaderName);
  if (statusColumnIndex === -1 || !rowNumbers || !rowNumbers.length) {
    return '';
  }

  for (let index = 0; index < rowNumbers.length; index += 1) {
    const rowNumber = rowNumbers[index];
    if (rowNumber < 2 || rowNumber > sheet.getLastRow()) {
      continue;
    }
    const statusValue = String(sheet.getRange(rowNumber, statusColumnIndex + 1).getDisplayValue() || '').trim();
    if (MASTER_SHEET_CONFIG.statusOptions.indexOf(statusValue) !== -1) {
      return statusValue;
    }
  }

  return '';
}

function applyPreservedManualStatusToRow_(row, headers, preservedStatus) {
  const statusColumnIndex = getHeaderIndex_(headers, MASTER_SHEET_CONFIG.statusHeaderName);
  if (statusColumnIndex === -1 || !preservedStatus) {
    return row;
  }
  row[statusColumnIndex] = preservedStatus;
  return row;
}

function readExistingManualStatuses_(sheet, sheetName, headers) {
  if (!isCompactTrackingSheet_(sheetName, headers)) {
    return {};
  }

  const statusColumnIndex = getHeaderIndex_(headers, MASTER_SHEET_CONFIG.statusHeaderName);
  if (statusColumnIndex === -1 || sheet.getLastRow() < 2 || sheet.getLastColumn() < headers.length) {
    return {};
  }

  const rowCount = sheet.getLastRow() - 1;
  const range = sheet.getRange(2, 1, rowCount, headers.length);
  const values = range.getDisplayValues();
  const formulas = range.getFormulas();
  const preserved = {};

  values.forEach(function (rowValues, index) {
    const statusValue = String(rowValues[statusColumnIndex] || '').trim();
    if (MASTER_SHEET_CONFIG.statusOptions.indexOf(statusValue) === -1) {
      return;
    }

    const nameFormula =
      formulas[index][MASTER_SHEET_CONFIG.nameColumnIndex - 1] ||
      rowValues[MASTER_SHEET_CONFIG.nameColumnIndex - 1];
    const customerId = sanitizeCustomerId_(extractCustomerIdFromFormula_(nameFormula));
    const phone = normalizePhone_(rowValues[MASTER_SHEET_CONFIG.phoneColumnIndex - 1]);

    if (customerId) {
      preserved['customer_id:' + customerId] = statusValue;
    }
    if (phone) {
      preserved['phone:' + phone] = statusValue;
    }
  });

  return preserved;
}

function applyPreservedManualStatuses_(sheet, sheetName, headers, rows) {
  const preserved = readExistingManualStatuses_(sheet, sheetName, headers);
  if (!Object.keys(preserved).length) {
    return rows;
  }

  (rows || []).forEach(function (row) {
    const customerId = sanitizeCustomerId_(extractCustomerIdFromRow_(row));
    const phone = normalizePhone_(readPhoneFromRow_(row));
    const preservedStatus =
      (customerId && preserved['customer_id:' + customerId]) ||
      (phone && preserved['phone:' + phone]) ||
      '';
    applyPreservedManualStatusToRow_(row, headers, preservedStatus);
  });

  return rows;
}

function applyStatusDropdown_(sheet, headers, rowCount) {
  const statusColumnIndex = getHeaderIndex_(headers, MASTER_SHEET_CONFIG.statusHeaderName);
  if (statusColumnIndex === -1) {
    return;
  }

  const bodyRowCount = Math.max(sheet.getMaxRows() - 1, rowCount - 1, 1);
  const validationRule = SpreadsheetApp.newDataValidation()
    .requireValueInList(MASTER_SHEET_CONFIG.statusOptions, true)
    .setAllowInvalid(false)
    .build();

  const range = sheet.getRange(2, statusColumnIndex + 1, bodyRowCount, 1);
  range.setDataValidation(validationRule);
  range.setHorizontalAlignment('center');
}
