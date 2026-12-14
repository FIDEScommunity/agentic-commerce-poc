# EMVCo DPC schema source

The two JSON schemas are transcribed without semantic changes from EMV Digital
Payment Credential Specification — Schema Framework v1.0 Draft 2, 8 May 2026,
Annex A.3.1 (printed pages 25–26) and A.5.1 (printed pages 32–34).
Page headers/footers were removed; JSON formatting was normalized.

Source: https://www.emvco.com/specifications/emv-digital-payment-credential-specification-schema-framework-v1-0-draft-associate-review-2-comment-period-ends-22-may-2026/

Copyright © 2026 EMVCo, LLC. All rights reserved. Reproduction, distribution and
other use is permitted only pursuant to the applicable agreement between the
user and EMVCo at www.emvco.com. EMV is a registered trademark or trademark of
EMVCo, LLC in the United States and other countries.

These are draft schemas, not a certification or a final published standard.
The payload schema validates the reconstructed claims after selective disclosure;
SD-JWT transport fields (_sd, _sd_alg) are processed separately.
