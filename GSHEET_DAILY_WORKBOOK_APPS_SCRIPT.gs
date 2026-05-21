/*
 * Google Apps Script Web App for the daily workbook.
 *
 * Usage:
 * 1. Bind this script to the daily Google Spreadsheet.
 * 2. Deploy as Web App.
 * 3. Execute as: Me
 * 4. Access: Anyone with the link
 * 5. Put the deployed URL into GSHEET_DAILY_WEBAPP_URL
 */

const DAILY_WORKBOOK_CONFIG = Object.freeze({
  summarySheetName: 'TongHop',
  managedSheetsPropertyKey: 'dailyWorkbookManagedSheets',
  invalidSheetNameChars: /[\[\]\*\?\/\\:]/g,
  maxSheetNameLength: 100,
  // Full daily rebuild can take a while; allow queued requests to wait
  // instead of failing immediately when another execution still holds the lock.
  lockWaitMs: 120000,
  headerBackground: '#0f766e',
  headerFontColor: '#ffffff',
  bodyFontColor: '#0f172a',
  summaryTabColor: '#0f766e',
  dailyTabColor: '#2563eb',
  headerRowHeight: 34,
  frozenRows: 1,
  frozenColumns: 3,
});

function doGet() {
  const spreadsheet = SpreadsheetApp.getActiveSpreadsheet();

  return jsonResponse_({
    ok: true,
    service: 'daily-workbook',
    spreadsheetName: spreadsheet.getName(),
    spreadsheetUrl: spreadsheet.getUrl(),
    managedSheets: readManagedSheetNames_(),
    actualSheets: spreadsheet.getSheets().map(function (sheet) {
      return sheet.getName();
    }),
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
    lock.waitLock(DAILY_WORKBOOK_CONFIG.lockWaitMs);
    if (payload.action === 'sync_daily_workbook') {
      return jsonResponse_(syncDailyWorkbook_(payload));
    }

    if (payload.action === 'sync_daily_sheet') {
      return jsonResponse_(syncDailySheet_(payload));
    }

    if (payload.action === 'upsert_daily_customer') {
      return jsonResponse_(upsertDailyCustomer_(payload));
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

function syncDailyWorkbook_(payload) {
  const spreadsheet = SpreadsheetApp.getActiveSpreadsheet();
  const headers = normalizeHeaders_(payload.headers);

  if (!headers.length) {
    throw new Error('Payload headers is empty');
  }

  const summarySheetName = sanitizeSheetName_(
    payload.summary_sheet_name || DAILY_WORKBOOK_CONFIG.summarySheetName
  );
  const summaryRows = normalizeRows_(payload.summary_rows, headers.length);
  const dailySheets = normalizeDailySheets_(payload.daily_sheets, headers.length);

  writeSheet_(spreadsheet, summarySheetName, headers, summaryRows, {
    tabColor: DAILY_WORKBOOK_CONFIG.summaryTabColor,
  });

  dailySheets.forEach(function (item) {
    writeSheet_(spreadsheet, item.sheetName, headers, item.rows, {
      tabColor: DAILY_WORKBOOK_CONFIG.dailyTabColor,
    });
  });

  const managedSheetNames = sortManagedSheetNames_([summarySheetName].concat(
    dailySheets.map(function (item) {
      return item.sheetName;
    })
  ));
  const removedSheets = deleteStaleManagedSheets_(spreadsheet, managedSheetNames);

  writeManagedSheetNames_(managedSheetNames);
  reorderManagedSheets_(spreadsheet, managedSheetNames);

  return {
    ok: true,
    group_by: payload.group_by || 'activity_date',
    summary_sheet_name: summarySheetName,
    summary_rows: summaryRows.length,
    daily_sheets: dailySheets.length,
    rows: dailySheets.reduce(function (total, item) {
      return total + item.rows.length;
    }, 0),
    removed_sheets: removedSheets,
  };
}

function syncDailySheet_(payload) {
  const spreadsheet = SpreadsheetApp.getActiveSpreadsheet();
  const headers = normalizeHeaders_(payload.headers);

  if (!headers.length) {
    throw new Error('Payload headers is empty');
  }

  const sheetName = sanitizeSheetName_(payload.sheet_name || 'KhongRoNgay');
  const rows = normalizeRows_(payload.rows, headers.length);
  const aliasSheet = findDailySheetByDate_(spreadsheet, sheetName);

  if (aliasSheet && aliasSheet.getName() !== sheetName) {
    aliasSheet.setName(sheetName);
  }

  writeSheet_(spreadsheet, sheetName, headers, rows, {
    tabColor: DAILY_WORKBOOK_CONFIG.dailyTabColor,
  });

  const nextManaged = sortManagedSheetNames_(mergeManagedSheetNames_(
    readManagedSheetNames_(),
    [sheetName]
  ));
  writeManagedSheetNames_(nextManaged);
  reorderManagedSheets_(spreadsheet, nextManaged);

  return {
    ok: true,
    action: 'sync_daily_sheet',
    sheet_name: sheetName,
    rows: rows.length,
    managedSheets: nextManaged,
  };
}

function upsertDailyCustomer_(payload) {
  const spreadsheet = SpreadsheetApp.getActiveSpreadsheet();
  const headers = normalizeHeaders_(payload.headers);

  if (!headers.length) {
    throw new Error('Payload headers is empty');
  }

  const sheetName = sanitizeSheetName_(payload.sheet_name || 'KhongRoNgay');
  const summarySheetName = sanitizeSheetName_(
    payload.summary_sheet_name || DAILY_WORKBOOK_CONFIG.summarySheetName
  );
  const normalizedRows = normalizeRows_([payload.row || []], headers.length);
  const row = normalizedRows.length ? normalizedRows[0] : [];
  const phone = normalizePhoneKey_(payload.phone || '');
  const phoneColumnIndex = normalizePhoneColumnIndex_(payload.phone_column_index, headers.length);
  const aliasSheet = findDailySheetByDate_(spreadsheet, sheetName);

  if (aliasSheet && aliasSheet.getName() !== sheetName) {
    aliasSheet.setName(sheetName);
  }

  upsertRowByPhone_(
    spreadsheet,
    sheetName,
    headers,
    row,
    phone,
    phoneColumnIndex,
    DAILY_WORKBOOK_CONFIG.dailyTabColor
  );
  upsertRowByPhone_(
    spreadsheet,
    summarySheetName,
    headers,
    row,
    phone,
    phoneColumnIndex,
    DAILY_WORKBOOK_CONFIG.summaryTabColor
  );

  const nextManaged = sortManagedSheetNames_(mergeManagedSheetNames_(
    readManagedSheetNames_(),
    [summarySheetName, sheetName]
  ));
  writeManagedSheetNames_(nextManaged);
  reorderManagedSheets_(spreadsheet, nextManaged);

  return {
    ok: true,
    action: 'upsert_daily_customer',
    sheet_name: sheetName,
    summary_sheet_name: summarySheetName,
    group_by: payload.group_by || 'activity_date',
    managedSheets: nextManaged,
  };
}

function writeSheet_(spreadsheet, sheetName, headers, rows, options) {
  const settings = options || {};
  let sheet = spreadsheet.getSheetByName(sheetName);

  if (!sheet) {
    sheet = spreadsheet.insertSheet(sheetName);
  }

  resetSheetBeforeWrite_(sheet);

  const values = [headers].concat(rows);
  const fullRange = sheet.getRange(1, 1, values.length, headers.length);
  fullRange.setValues(values);
  styleWrittenSheet_(sheet, headers, values.length);

  if (settings.tabColor) {
    sheet.setTabColor(settings.tabColor);
  }
}

function upsertRowByPhone_(spreadsheet, sheetName, headers, row, phone, phoneColumnIndex, tabColor) {
  let sheet = spreadsheet.getSheetByName(sheetName);

  if (!sheet) {
    sheet = spreadsheet.insertSheet(sheetName);
  }

  ensureSheetHeaders_(sheet, headers, tabColor);

  const rowIndex = phone ? findRowIndexByPhone_(sheet, phone, phoneColumnIndex) : 0;
  if (rowIndex > 0) {
    sheet.getRange(rowIndex, 1, 1, headers.length).setValues([row]);
  } else {
    sheet.getRange(sheet.getLastRow() + 1, 1, 1, headers.length).setValues([row]);
  }

  applyUpsertSheetStyling_(sheet, headers, tabColor);
}

function ensureSheetHeaders_(sheet, headers, tabColor) {
  const expectedHeaderJson = JSON.stringify(headers);
  const currentLastRow = sheet.getLastRow();
  const currentLastColumn = sheet.getLastColumn();
  let needsRewrite = currentLastRow < 1 || currentLastColumn < headers.length;

  if (!needsRewrite) {
    const currentHeaders = sheet.getRange(1, 1, 1, headers.length).getValues()[0].map(normalizeCellValue_);
    needsRewrite = JSON.stringify(currentHeaders) !== expectedHeaderJson;
  }

  if (needsRewrite) {
    resetSheetBeforeWrite_(sheet);
    sheet.getRange(1, 1, 1, headers.length).setValues([headers]);
  }

  applyUpsertSheetStyling_(sheet, headers, tabColor);
}

function applyUpsertSheetStyling_(sheet, headers, tabColor) {
  const rowCount = Math.max(sheet.getLastRow(), 1);
  const columnCount = headers.length;
  const headerRange = sheet.getRange(1, 1, 1, columnCount);
  const bodyRowCount = Math.max(rowCount - 1, 0);

  headerRange
    .setFontWeight('bold')
    .setFontSize(11)
    .setHorizontalAlignment('center')
    .setBackground(DAILY_WORKBOOK_CONFIG.headerBackground)
    .setFontColor(DAILY_WORKBOOK_CONFIG.headerFontColor)
    .setWrap(true)
    .setBorder(true, true, true, true, true, true, '#0b5d56', SpreadsheetApp.BorderStyle.SOLID_MEDIUM);

  if (bodyRowCount > 0) {
    sheet
      .getRange(2, 1, bodyRowCount, columnCount)
      .setFontFamily('Arial')
      .setFontColor(DAILY_WORKBOOK_CONFIG.bodyFontColor)
      .setVerticalAlignment('middle')
      .setFontSize(10);
  }

  sheet.setFrozenRows(Math.min(DAILY_WORKBOOK_CONFIG.frozenRows, rowCount));
  sheet.setFrozenColumns(Math.min(DAILY_WORKBOOK_CONFIG.frozenColumns, columnCount));
  sheet.setRowHeight(1, DAILY_WORKBOOK_CONFIG.headerRowHeight);
  applyColumnLayout_(sheet, headers, rowCount);

  const existingFilter = sheet.getFilter();
  if (!existingFilter && bodyRowCount > 0) {
    sheet.getRange(1, 1, rowCount, columnCount).createFilter();
  }
  if (existingFilter && bodyRowCount === 0) {
    existingFilter.remove();
  }

  if (tabColor) {
    sheet.setTabColor(tabColor);
  }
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
  const columnCount = headers.length;
  const fullRange = sheet.getRange(1, 1, rowCount, columnCount);
  const headerRange = sheet.getRange(1, 1, 1, columnCount);
  const bodyRowCount = Math.max(rowCount - 1, 0);

  fullRange
    .setFontFamily('Arial')
    .setFontColor(DAILY_WORKBOOK_CONFIG.bodyFontColor)
    .setVerticalAlignment('middle');

  headerRange
    .setFontWeight('bold')
    .setFontSize(11)
    .setHorizontalAlignment('center')
    .setBackground(DAILY_WORKBOOK_CONFIG.headerBackground)
    .setFontColor(DAILY_WORKBOOK_CONFIG.headerFontColor)
    .setWrap(true)
    .setBorder(true, true, true, true, true, true, '#0b5d56', SpreadsheetApp.BorderStyle.SOLID_MEDIUM);

  if (bodyRowCount > 0) {
    sheet
      .getRange(2, 1, bodyRowCount, columnCount)
      .setFontSize(10);
  }

  sheet.setFrozenRows(Math.min(DAILY_WORKBOOK_CONFIG.frozenRows, rowCount));
  sheet.setFrozenColumns(Math.min(DAILY_WORKBOOK_CONFIG.frozenColumns, columnCount));
  sheet.setRowHeight(1, DAILY_WORKBOOK_CONFIG.headerRowHeight);

  applyColumnLayout_(sheet, headers, rowCount);

  if (bodyRowCount > 0) {
    fullRange.createFilter();
    sheet.setRowHeight(1, DAILY_WORKBOOK_CONFIG.headerRowHeight);
  }
}

function applyColumnLayout_(sheet, headers, rowCount) {
  const columnCount = headers.length;
  const bodyRowCount = Math.max(rowCount - 1, 0);

  headers.forEach(function (header, index) {
    const column = index + 1;
    const preferredWidth = getPreferredColumnWidth_(header);
    const currentWidth = sheet.getColumnWidth(column);
    sheet.setColumnWidth(column, Math.max(currentWidth, preferredWidth));

    const targetRange = bodyRowCount > 0
      ? sheet.getRange(2, column, bodyRowCount, 1)
      : sheet.getRange(1, column, 1, 1);

    targetRange.setWrapStrategy(getWrapStrategyForHeader_(header));
    targetRange.setHorizontalAlignment(getAlignmentForHeader_(header));

    if (isPlainTextHeader_(header)) {
      targetRange.setNumberFormat('@');
    }
  });

  sheet.getRange(1, 1, 1, columnCount).setWrapStrategy(SpreadsheetApp.WrapStrategy.WRAP);
}
function getPreferredColumnWidth_(header) {
  const wideColumns = {
    'Thời điểm gần nhất': 145,
    'Họ tên': 220,
    'SĐT': 135,
    'Địa chỉ': 220,
    'Nguồn': 120,
    'Cửa hàng': 120,
    'SP quan tâm mới nhất': 190,
    'Cấu hình mong muốn': 150,
    'Dung lượng mong muốn': 150,
    'Budget min': 110,
    'Budget max': 110,
    'Nhu cầu mới nhất': 150,
    'Lịch sử nhu cầu': 220,
    'Chi tiết nhu cầu mới nhất': 260,
    'Lịch sử chi tiết nhu cầu': 320,
    'Tổng chi tiêu': 120,
    'Ngày tạo': 145,
    'Ghi chú': 260,
    'Dung lượng': 120,
    'Ngân sách theo sản phẩm': 150,
    'Màn hình': 140,
    'Chip': 160,
    'RAM': 110,
    'ROM': 110,
    'Camera sau': 160,
    'Camera trước': 160,
  };

  return wideColumns[header] || 130;
}

function getWrapStrategyForHeader_(header) {
  const wrapHeaders = {
    'Địa chỉ': true,
    'SP quan tâm mới nhất': true,
    'Chi tiết nhu cầu mới nhất': true,
    'Ghi chú': true,
  };

  return wrapHeaders[header]
    ? SpreadsheetApp.WrapStrategy.WRAP
    : SpreadsheetApp.WrapStrategy.CLIP;
}

function getAlignmentForHeader_(header) {
  const centeredHeaders = {
    'Thời điểm gần nhất': true,
    'SĐT': true,
    'Nguồn': true,
    'Cửa hàng': true,
    'Cấu hình mong muốn': true,
    'Dung lượng mong muốn': true,
    'Nhu cầu mới nhất': true,
    'Ngày tạo': true,
    'Dung lượng': true,
    'Màn hình': true,
    'Chip': true,
    'RAM': true,
    'ROM': true,
    'Camera sau': true,
    'Camera trước': true,
  };
  const rightAlignedHeaders = {
    'Budget min': true,
    'Budget max': true,
    'Tổng chi tiêu': true,
    'Ngân sách theo sản phẩm': true,
  };

  if (rightAlignedHeaders[header]) {
    return 'right';
  }

  if (centeredHeaders[header]) {
    return 'center';
  }

  return 'left';
}

function isPlainTextHeader_(header) {
  return header === 'SĐT';
}

function normalizePhoneKey_(value) {
  const digits = String(value || '').replace(/\D/g, '');
  if (!digits) {
    return '';
  }

  if (digits.length === 11 && digits.indexOf('84') === 0) {
    return '0' + digits.slice(2);
  }

  if (digits.length === 9) {
    return '0' + digits;
  }

  return digits;
}

function normalizePhoneColumnIndex_(value, headerWidth) {
  const fallback = 3;
  const parsed = Number(value || fallback);
  if (!parsed || parsed < 1) {
    return fallback;
  }
  return Math.min(Math.floor(parsed), Math.max(headerWidth, fallback));
}

function findRowIndexByPhone_(sheet, phone, phoneColumnIndex) {
  const indexes = findRowIndexesByPhone_(sheet, phone, phoneColumnIndex);
  return indexes.length ? indexes[0] : 0;
}

function findRowIndexesByPhone_(sheet, phone, phoneColumnIndex) {
  const normalizedPhone = normalizePhoneKey_(phone);
  if (!normalizedPhone || sheet.getLastRow() < 2) {
    return [];
  }

  const values = sheet
    .getRange(2, phoneColumnIndex, sheet.getLastRow() - 1, 1)
    .getValues();

  const rowIndexes = [];
  values.forEach(function (item, index) {
    if (normalizePhoneKey_(item[0]) === normalizedPhone) {
      rowIndexes.push(index + 2);
    }
  });
  return rowIndexes;
}

function reorderManagedSheets_(spreadsheet, managedSheetNames) {
  sortManagedSheetNames_(managedSheetNames).forEach(function (sheetName, index) {
    const sheet = spreadsheet.getSheetByName(sheetName);
    if (!sheet) {
      return;
    }

    spreadsheet.setActiveSheet(sheet, false);
    spreadsheet.moveActiveSheet(index + 1);
  });
}

function deleteStaleManagedSheets_(spreadsheet, desiredSheetNames) {
  const desiredSet = {};
  desiredSheetNames.forEach(function (name) {
    desiredSet[name] = true;
  });

  const previousManaged = readManagedSheetNames_();
  const removed = [];

  previousManaged.forEach(function (sheetName) {
    if (desiredSet[sheetName]) {
      return;
    }

    const sheet = spreadsheet.getSheetByName(sheetName);
    if (!sheet) {
      return;
    }

    if (spreadsheet.getSheets().length <= 1) {
      return;
    }

    spreadsheet.deleteSheet(sheet);
    removed.push(sheetName);
  });

  return removed;
}

function normalizeDailySheets_(items, headerWidth) {
  const byName = {};

  asArray_(items).forEach(function (item) {
    const rawName = item && item.sheet_name ? item.sheet_name : 'KhongRoNgay';
    const sheetName = sanitizeSheetName_(rawName);
    const rows = normalizeRows_(item && item.rows, headerWidth);

    if (!byName[sheetName]) {
      byName[sheetName] = {
        sheetName: sheetName,
        rows: [],
      };
    }

    byName[sheetName].rows = byName[sheetName].rows.concat(rows);
  });

  return Object.keys(byName)
    .sort(compareDailySheetNamesDesc_)
    .map(function (sheetName) {
      return byName[sheetName];
    });
}

function normalizeHeaders_(headers) {
  return asArray_(headers).map(function (value) {
    return normalizeCellValue_(value);
  });
}

function normalizeRows_(rows, headerWidth) {
  return asArray_(rows).map(function (row) {
    const normalized = asArray_(row).map(function (value) {
      return normalizeCellValue_(value);
    });

    if (headerWidth > 0 && normalized.length > headerWidth) {
      normalized.length = headerWidth;
    }

    while (normalized.length < headerWidth) {
      normalized.push('');
    }

    return normalized;
  });
}

function normalizeCellValue_(value) {
  if (value === null || typeof value === 'undefined') {
    return '';
  }

  if (value instanceof Date) {
    return value;
  }

  const valueType = typeof value;
  if (valueType === 'string' || valueType === 'number' || valueType === 'boolean') {
    return value;
  }

  return JSON.stringify(value);
}

function sanitizeSheetName_(name) {
  const raw = String(name || '').trim() || 'Sheet';
  const cleaned = raw
    .replace(DAILY_WORKBOOK_CONFIG.invalidSheetNameChars, '-')
    .slice(0, DAILY_WORKBOOK_CONFIG.maxSheetNameLength)
    .trim();

  return cleaned || 'Sheet';
}

function parseDailySheetDate_(sheetName) {
  const raw = String(sheetName || '').trim();
  const match = raw.match(/^(\d{4})[-_](\d{2})[-_](\d{2})$/);
  if (!match) {
    return null;
  }

  return {
    year: Number(match[1]),
    month: Number(match[2]),
    day: Number(match[3]),
  };
}

function formatDailySheetDate_(dateParts) {
  if (!dateParts) {
    return '';
  }

  return [
    String(dateParts.year).padStart(4, '0'),
    String(dateParts.month).padStart(2, '0'),
    String(dateParts.day).padStart(2, '0'),
  ].join('_');
}

function normalizeManagedSheetName_(sheetName) {
  const parsed = parseDailySheetDate_(sheetName);
  return parsed ? formatDailySheetDate_(parsed) : String(sheetName || '').trim();
}

function findDailySheetByDate_(spreadsheet, targetSheetName) {
  const targetDate = parseDailySheetDate_(targetSheetName);
  if (!targetDate) {
    return spreadsheet.getSheetByName(targetSheetName);
  }

  const normalizedTarget = formatDailySheetDate_(targetDate);
  const sheets = spreadsheet.getSheets();
  for (let index = 0; index < sheets.length; index += 1) {
    const sheet = sheets[index];
    const normalizedCurrent = normalizeManagedSheetName_(sheet.getName());
    if (normalizedCurrent === normalizedTarget) {
      return sheet;
    }
  }

  return null;
}

function parsePayload_(e) {
  if (!e || !e.postData || !e.postData.contents) {
    throw new Error('Missing request body');
  }

  return JSON.parse(e.postData.contents);
}

function asArray_(value) {
  return Array.isArray(value) ? value : [];
}

function readManagedSheetNames_() {
  const raw = PropertiesService.getDocumentProperties().getProperty(
    DAILY_WORKBOOK_CONFIG.managedSheetsPropertyKey
  );

  if (!raw) {
    return [];
  }

  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch (error) {
    return [];
  }
}

function writeManagedSheetNames_(sheetNames) {
  PropertiesService.getDocumentProperties().setProperty(
    DAILY_WORKBOOK_CONFIG.managedSheetsPropertyKey,
    JSON.stringify(sortManagedSheetNames_(mergeManagedSheetNames_([], sheetNames)))
  );
}

function mergeManagedSheetNames_(existingSheetNames, nextSheetNames) {
  const uniqueNames = [];
  const seen = {};

  asArray_(existingSheetNames)
    .concat(asArray_(nextSheetNames))
    .forEach(function (sheetName) {
      const normalizedName = normalizeManagedSheetName_(sheetName);

      if (!normalizedName || seen[normalizedName]) {
        return;
      }

      seen[normalizedName] = true;
      uniqueNames.push(normalizedName);
    });

  return uniqueNames;
}

function compareDailySheetNamesDesc_(leftName, rightName) {
  const leftParsed = parseDailySheetDate_(leftName);
  const rightParsed = parseDailySheetDate_(rightName);

  if (!leftParsed && !rightParsed) {
    return String(leftName || '').localeCompare(String(rightName || ''));
  }
  if (!leftParsed) {
    return 1;
  }
  if (!rightParsed) {
    return -1;
  }

  const leftKey = formatDailySheetDate_(leftParsed);
  const rightKey = formatDailySheetDate_(rightParsed);
  if (leftKey === rightKey) {
    return 0;
  }
  return leftKey < rightKey ? 1 : -1;
}

function sortManagedSheetNames_(sheetNames) {
  const summarySheetName = normalizeManagedSheetName_(DAILY_WORKBOOK_CONFIG.summarySheetName);
  const uniqueNames = mergeManagedSheetNames_([], sheetNames);
  const otherNames = uniqueNames.filter(function (sheetName) {
    return sheetName !== summarySheetName;
  });

  otherNames.sort(compareDailySheetNamesDesc_);

  if (uniqueNames.indexOf(summarySheetName) === -1) {
    return otherNames;
  }

  return [summarySheetName].concat(otherNames);
}

function jsonResponse_(payload) {
  return ContentService
    .createTextOutput(JSON.stringify(payload))
    .setMimeType(ContentService.MimeType.JSON);
}
