# Run the two-chair purchase

Use the default configuration, with no .env file. Run the health checks first. All people, companies and payment instruments in this scenario are fictional.

1. Open http://localhost:5180 and select **Testopdracht: 2 bureaustoelen met keuze uit twee winkels** or its English equivalent. This guided path does not require a language model.
2. Choose a chair. The automated example uses CHR-E100-BK. Enter a total budget of EUR 1,500 and allow both Dutch Office Store and Tulip Office Store. Review the delivery address and date. Use a fictional Dutch address in Rotterdam and a future date if prompted.
3. Submit the request for approval. Record the permitted shops, budget and quantity. The request alone does not authorise a payment.
4. Open http://localhost:5190 as Mark van Dijk, the fictional finance director. Find the pending request. Review the purchase conditions and approve the purchase and payment separately. Use the simulated payment path. The demo account selection represents an internal approval, not a real identity check.
5. Return to the shopping agent. Allow time for execution. Compare the selected merchant, order lines, payment status and total to the approved brief. A completed simulated order does not move money or ship goods.
6. In the wallet administration view inspect the mandate and verification details. Compare the approved limits with the evidence of the final transaction. See [Trust and verification](trust-and-verification.md).

## Try a constraint

Repeat with only Tulip Office Store allowed. Choose the same chair, subject to stock. The agent must not switch to Dutch Office Store. Alternatively, withhold payment approval and check that no autonomous purchase completes. Use a new request for each run. Stock and previous orders persist locally.
