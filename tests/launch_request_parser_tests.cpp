#include "host/launch_request_parser.h"
#include "test_check.h"

#include <string>

using shared_engine::hot_attach::DecodeLauncherFields;
using shared_engine::hot_attach::LauncherFields;

namespace {

void AcceptsValidFieldsAndClearsTheOutputBeforeParsing() {
    LauncherFields fields{};
    fields[0][0] = 'x';
    CHECK(DecodeLauncherFields("5555\r\naccount-token\r\nrelease-token\r\n1\r\nYWJjKys=\r\n", fields));
    CHECK(std::string(fields[0].data()) == "5555");
    CHECK(std::string(fields[1].data()) == "account-token");
    CHECK(std::string(fields[4].data()) == "YWJjKys=");
}

void RejectsMalformedOrTrailingRequests() {
    for (const std::string request : {
             "0\na\nb\n1\nc\n", "65536\na\nb\n1\nc\n", "5555\na b\nb\n1\nc\n",
             "5555\na\nb\n0\nc\n", "5555\na\nb\n1\nnot@allowed\n", "5555\na\nb\n1\n\n",
             "5555\na\nb\n1\nc\nextra"}) {
        LauncherFields fields{};
        CHECK(!DecodeLauncherFields(request, fields));
        CHECK(fields[0][0] == '\0');
    }
    std::string embedded = "5555\na\nb\n1\nc\n";
    embedded.push_back('\0');
    LauncherFields fields{};
    CHECK(!DecodeLauncherFields(embedded, fields));
    CHECK(fields[0][0] == '\0');
}

void RejectsMissingOrOversizedFields() {
    LauncherFields fields{};
    CHECK(!DecodeLauncherFields("5555\na\nb\n1", fields));
    CHECK(!DecodeLauncherFields("5555\n" + std::string(256, 'a') + "\nb\n1\nc\n", fields));
}

} // namespace

int main() {
    AcceptsValidFieldsAndClearsTheOutputBeforeParsing();
    RejectsMalformedOrTrailingRequests();
    RejectsMissingOrOversizedFields();
}
