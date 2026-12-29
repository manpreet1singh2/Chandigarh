# Connect Facebook and Instagram

These steps need your own login, phone and codes.

1. **Facebook Page.** Create a Page named exactly `Update24 Chandigarh`. Category: Local & travel website (or the closest offered).
2. **Instagram.** Create `update24chandigarh` and switch it to a professional account. If you use another name, change `expected_accounts` in `config/settings.yml`.
3. **Link them.** Page settings > Linked accounts > Instagram.
4. **Artwork and text.** Run `python -m tricity brand` for the pictures. Bios are below.
5. **Meta app.** At developers.facebook.com create a Business app in your business portfolio, and add the Instagram and Pages use cases.
6. **Token.** Business settings > System users > add an admin system user, assign the Page, the Instagram account and the app, then Generate token, expiry **Never**, with the permissions listed in `.env.example`.
7. **Secrets.** In this repository: Settings > Secrets and variables > Actions. Add `META_ACCESS_TOKEN`. The Page and Instagram IDs are looked up from it; add `FB_PAGE_ID` and `IG_USER_ID` only if that fails. Never paste a token in an issue, a file or a chat.
8. **Test.** Actions > Publishing > Run workflow > `dry run`. It confirms the accounts and checks the next approved reel without posting.

The system refuses to post if the Page or Instagram name is not in `expected_accounts` in `config/settings.yml`, so it can never post to another page of yours.

## Profile text
**Instagram bio** (under 150 characters)
> Kahan jaana hai, yahan dekho.
> Chandigarh, Mohali, Panchkula
> Cafes, events, weekend plans, kharcha

**Facebook description**
> A local guide to Chandigarh, Mohali and Panchkula: what's on, where to go, and what it costs. Dates and prices are checked against a source before we post.
