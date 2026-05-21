# Google Sheet Master Workbook Apps Script

File [`GSHEET_MASTER_APPS_SCRIPT.gs`](./GSHEET_MASTER_APPS_SCRIPT.gs) la ban Apps Script moi cho file `Master`.

## Muc tieu

- Upsert realtime theo `customer_id` truoc.
- Fallback theo `phone` neu payload cu chua gui `customer_id`.
- Neu phat hien nhieu dong trung, giu 1 dong va xoa phan du.
- Realtime upsert dua KH moi/cap nhat len ngay dau bang, ngay duoi header.
- Van ho tro `sync_all` de full rebuild tu Django.
- Cac tab `TheoDoiNhanh*` co dropdown o cot `Trang thai` voi 3 gia tri:
  `Chua lien he`, `Da lien he`, `Da bao gia`.
- Khi full sync / upsert lai, script co gang giu nguyen gia tri `Trang thai`
  ma nhan vien da chon tren cac tab `TheoDoiNhanh*`.
- Khi khach cu nhan tin sang ngay moi, realtime upsert vao
  `TheoDoiNhanh_YYYY_MM_DD` moi se xoa dong cu cua khach do khoi cac tab
  `TheoDoiNhanh_YYYY_MM_DD` ngay truoc de tranh bi gom ve ngay cu.
- Tu dong sap xep tab theo thu tu on dinh:
  `KhachHang`, `TheoDoiNhanh`, roi `TheoDoiNhanh_YYYY_MM_DD` tu moi den cu.

## Contract payload

### `upsert`

```json
{
  "action": "upsert",
  "phone": "0912345678",
  "customer_id": "550e8400-e29b-41d4-a716-446655440000",
  "row": ["...", "..."]
}
```

### `sync_all`

```json
{
  "action": "sync_all",
  "headers": ["..."],
  "rows": [["..."]]
}
```

## Deploy

1. Mo file Google Sheet `Master`.
2. Vao `Extensions -> Apps Script`.
3. Dan noi dung file [`GSHEET_MASTER_APPS_SCRIPT.gs`](./GSHEET_MASTER_APPS_SCRIPT.gs).
4. `Deploy -> New deployment -> Web app`.
5. `Execute as: Me`.
6. `Who has access: Anyone with the link`.
7. Cap nhat URL vao `GSHEET_WEBAPP_URL`.

## Kiem tra nhanh

- `GET` vao Web App phai tra JSON co `service = "master-workbook"`.
- Chay 1 lan sync 1 customer tu Django.
- Neu Sheet dang co nhieu dong cung `customer_id`, lan `upsert` tiep theo se tu xoa bot dong trung.
- Neu KH moi duoc tao tu web, dong moi se len ngay duoi header thay vi append xuong cuoi bang.
- O cac tab `TheoDoiNhanh*`, cot `Trang thai` phai hien dropdown va cho phep chon
  `Chua lien he` / `Da lien he` / `Da bao gia`.

## Luu y

- Script nay khong can them cot `customer_id` hien tren Sheet.
- `customer_id` duoc doc tu payload va fallback bang cach parse UUID trong cong thuc `HYPERLINK(...)` o cot `Ho ten`.
- Neu muon dong bo ngay lap tuc tren server, deploy script moi truoc, sau do restart worker Google Sheet.
