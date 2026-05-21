# Google Sheet Daily Workbook

Backend da gui them payload moi cho file daily:

```json
{
  "action": "sync_daily_workbook",
  "headers": ["..."],
  "summary_sheet_name": "TongHop",
  "summary_rows": [["..."]],
  "group_by": "activity_date",
  "daily_sheets": [
    {
      "sheet_name": "2026_04_01",
      "rows": [["..."]]
    }
  ]
}
```

Apps Script cua file daily can:

1. Tao hoac clear tab `TongHop`, ghi `headers` + `summary_rows`.
2. Tao hoac clear tung tab trong `daily_sheets`, ghi `headers` + `rows`.
3. Ho tro realtime `upsert_daily_customer`: cap nhat tab `TongHop` va upsert vao tab ngay duoc gui trong payload, khong xoa KH khoi tab ngay cu.
4. Khong dong vao file master hien tai.

Mau `doPost(e)` toi thieu:

```javascript
function doPost(e) {
  const data = JSON.parse(e.postData.contents || '{}');
  const ss = SpreadsheetApp.getActiveSpreadsheet();

  if (data.action === 'sync_daily_workbook') {
    writeSheet_(ss, data.summary_sheet_name || 'TongHop', data.headers || [], data.summary_rows || []);

    (data.daily_sheets || []).forEach(item => {
      writeSheet_(ss, item.sheet_name, data.headers || [], item.rows || []);
    });

    return ContentService
      .createTextOutput(JSON.stringify({ ok: true, daily_sheets: (data.daily_sheets || []).length }))
      .setMimeType(ContentService.MimeType.JSON);
  }

  return ContentService
    .createTextOutput(JSON.stringify({ ok: false, error: 'Unsupported action' }))
    .setMimeType(ContentService.MimeType.JSON);
}

function writeSheet_(ss, sheetName, headers, rows) {
  let sheet = ss.getSheetByName(sheetName);
  if (!sheet) {
    sheet = ss.insertSheet(sheetName);
  }

  sheet.clearContents();

  const values = [headers].concat(rows || []);
  if (values.length > 0 && values[0].length > 0) {
    sheet.getRange(1, 1, values.length, values[0].length).setValues(values);
  }
}
```

Khuyen nghi:

- File master dung Apps Script/Web App cu.
- File daily dung mot Apps Script/Web App rieng, URL gan vao `GSHEET_DAILY_WEBAPP_URL`.
- Nhom theo `activity_date` de moi ngay khach co hoat dong se giu 1 dong rieng trong tab ngay do.
- 1 khach co the xuat hien o nhieu tab `YYYY_MM_DD` khac nhau neu nhan tin lai qua nhieu ngay.
- Sap xep tab theo thu tu on dinh: `TongHop` dung dau, sau do cac tab `YYYY_MM_DD` tu moi den cu.
