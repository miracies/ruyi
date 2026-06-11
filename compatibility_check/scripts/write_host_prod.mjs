import fs from "node:fs/promises";
import { FileBlob, SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const baseDir = "D:/VMware/Project/vivo";
function argValue(name, fallback) {
  const index = process.argv.indexOf(name);
  return index >= 0 && process.argv[index + 1] ? process.argv[index + 1] : fallback;
}

const payloadPath = argValue("--payload", `${baseDir}/host_prod_rows.json`);
const outputPath = argValue("--output", `${baseDir}/host_prod.xlsx`);
const headers = [
  "\u96c6\u7fa4\u540d\u79f0",
  "\u670d\u52a1\u5668\u578b\u53f7",
  "ESXi\u7248\u672c",
  "\u90e8\u4ef6\u578b\u53f7/\u786c\u4ef6ID\u53f7",
  "\u5f53\u524d\u56fa\u4ef6\u9a71\u52a8\u7248\u672c",
  "\u68c0\u67e5\u7ed3\u679c",
];

const payload = JSON.parse(await fs.readFile(payloadPath, "utf8"));
const rows = payload.rows;

const workbook = Workbook.create();
const sheet = workbook.worksheets.add("Sheet1");

const lastRow = rows.length;
sheet.getRange(`A1:F${lastRow}`).values = rows;

sheet.getRange(`A1:F${lastRow}`).format = {
  font: { name: "Microsoft YaHei", size: 10, color: "#111827" },
  verticalAlignment: "top",
  wrapText: true,
  borders: { preset: "all", style: "thin", color: "#D1D5DB" },
};

for (let r = 1; r <= lastRow; r += 1) {
  const row = rows[r - 1];
  if (headers.every((header, index) => row[index] === header)) {
    sheet.getRange(`A${r}:F${r}`).format = {
      fill: "#459B36",
      font: { name: "Microsoft YaHei", size: 10, bold: true, color: "#FFFFFF" },
      horizontalAlignment: "center",
      verticalAlignment: "center",
      wrapText: true,
      borders: { preset: "all", style: "thin", color: "#2F6B25" },
    };
  }
}

sheet.getRange("A:A").format.columnWidthPx = 220;
sheet.getRange("B:B").format.columnWidthPx = 190;
sheet.getRange("C:C").format.columnWidthPx = 95;
sheet.getRange("D:D").format.columnWidthPx = 255;
sheet.getRange("E:E").format.columnWidthPx = 360;
sheet.getRange("F:F").format.columnWidthPx = 300;
sheet.getRange(`C1:C${lastRow}`).format.horizontalAlignment = "center";

const output = await SpreadsheetFile.exportXlsx(workbook);
await output.save(outputPath);

const verify = await SpreadsheetFile.importXlsx(await FileBlob.load(outputPath));
const errors = await verify.inspect({
  kind: "match",
  searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A",
  options: { useRegex: true, maxResults: 20 },
  summary: "final formula error scan",
});

console.log(
  JSON.stringify(
    {
      outputPath,
      rowCount: lastRow,
      validation: payload.validation,
      formulaErrorScan: errors.ndjson,
    },
    null,
    2,
  ),
);
