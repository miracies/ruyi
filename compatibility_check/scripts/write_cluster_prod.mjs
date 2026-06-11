import fs from "node:fs/promises";
import { FileBlob, SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const baseDir = "D:/VMware/Project/vivo";
const payloadPath = `${baseDir}/cluster_prod_rows.json`;
const outputPath = `${baseDir}/cluster_prod.xlsx`;

const payload = JSON.parse(await fs.readFile(payloadPath, "utf8"));
const rows = payload.rows;

const workbook = Workbook.create();
const sheet = workbook.worksheets.add("Sheet1");

const lastRow = rows.length;
sheet.getRange(`A1:E${lastRow}`).values = rows;

sheet.getRange("A2:E2").format = {
  fill: "#D9EAF7",
  font: { name: "微软雅黑", size: 11, bold: true, color: "#111827" },
  horizontalAlignment: "center",
  verticalAlignment: "center",
  wrapText: true,
  borders: { preset: "all", style: "thin", color: "#9CA3AF" },
};

sheet.getRange(`A3:E${lastRow}`).format = {
  font: { name: "微软雅黑", size: 10, color: "#111827" },
  verticalAlignment: "top",
  wrapText: true,
  borders: { preset: "all", style: "thin", color: "#D1D5DB" },
};

sheet.getRange(`A1:E${lastRow}`).format.wrapText = true;
sheet.getRange("A:A").format.columnWidthPx = 220;
sheet.getRange("B:B").format.columnWidthPx = 80;
sheet.getRange("C:C").format.columnWidthPx = 130;
sheet.getRange("D:D").format.columnWidthPx = 620;
sheet.getRange("E:E").format.columnWidthPx = 420;
sheet.getRange(`B3:C${lastRow}`).format.horizontalAlignment = "center";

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
