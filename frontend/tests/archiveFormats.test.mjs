import test from "node:test";
import assert from "node:assert/strict";
import { archiveFormats, savedArchiveFormat, archiveName, changeArchivePath, destinationError } from "../src/archiveFormats.ts";

test("Package migrates previous Python selections and falls back for retired formats", () => {
  assert.equal(savedArchiveFormat("python-direct").id, "python-engine");
  assert.equal(savedArchiveFormat("python").id, "python-engine");
  assert.equal(savedArchiveFormat("ifpkg").id, "mpkg");
  assert.equal(savedArchiveFormat(undefined).id, "mpkg");
  assert.deepEqual(archiveFormats.map(item => item.id), ["mpkg", "python-engine", "zip", "tar.gz", "ear"]);
  for (const format of archiveFormats) assert.equal(savedArchiveFormat(format.id), format);
});

test("all format switches preserve the output folder, version and target", () => {
  const filename = format => archiveName("orders", "1.2.3", "on-prem", format);
  assert.equal(filename("python-direct"), "orders-1.2.3-on-prem.pympkg");
  assert.equal(filename("python-engine"), "orders-1.2.3-on-prem.pympkg");
  for (const folder of ["C:\\exports.v1\\", "/tmp/test.zip/"]) {
    for (const from of archiveFormats) for (const to of archiveFormats) {
      assert.equal(changeArchivePath(folder + filename(from.id), from.id, to.id), folder + filename(to.id));
      assert.equal(changeArchivePath("", from.id, to.id), "");
    }
  }
});

test("Control Plane URL validation checks the destination before sending a deployment", () => {
  for (const url of ["http://127.0.0.1:9080", "https://dev.example.org/control/"]) assert.equal(destinationError(url), "");
  for (const url of ["", "file:///tmp", "https://", "http://localhost:65536", "https://user:pass@example.org", "https://host/?token=test", "https://host/#app"]) assert.ok(destinationError(url));
});
