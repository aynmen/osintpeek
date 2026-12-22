# Responsible use of OsintPeek

## Allowed
- Checking your own accounts, name and domains.
- Security work or research for which you have written permission from the target.
- Documenting that somebody impersonates you, or a person who has authorised you, in order to report it.

## Not allowed
- Stalking, harassing, blackmailing or exposing a person, or publishing their data.
- Collecting information about minors.
- Probing domains (`--probe`) that you neither own nor have permission to test.
- Deciding about a person (a job, housing, credit) on the basis of the results.

## What OsintPeek deliberately does not do
- It does not guess e-mail addresses or test whether a mailbox exists.
- It does not recognise faces, or infer a person's location or time zone from their activity.
- It does not read e-mail addresses from git histories.
- It does not solve CAPTCHAs or get past logins.
- It does not collect pictures or e-mail addresses from platforms for children.
- It does not guess subdomains, and it never claims a service after a takeover hint.

## Data
- Nothing is saved before you agree. Whole pages are not stored, only the extracted information, unless you capture evidence.
- Saved files are readable by your account only (0600 on Linux, your user folder on Windows), but they are **not encrypted**. Use an encrypted disk if they are sensitive.
- Delete them when you no longer need them: `osintpeek purge`.
- The username is sent to the sites that are checked, and the domain name to the public sources and to Google's DNS service.

A matching name does not prove an identity. Review the evidence yourself before you draw any conclusion, and follow the laws of your country.
