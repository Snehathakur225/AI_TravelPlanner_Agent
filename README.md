# AI Travel Planner

## Setup (Windows PowerShell)

1. Copy `.env.example` to `.env` and enter your Gemini API key. For email, enter `EMAIL_ADDRESS`; SMTP also needs a 16-character Google App Password.
2. Install the requirements with `python -m pip install -r requirements.txt`.
3. Run `python -m streamlit run main.py`.
4. Generate the plan, review it, then select **Approve & Send Email** to send it. If delivery fails, read the shown error and use **Retry Sending Email** after fixing the setting or connection.

The itinerary is returned as Markdown with day-wise Morning, Afternoon, Evening, food, and cost sections. `.env` and virtual environments are intentionally excluded from the project package.

## Gmail SMTP blocked? Use Gmail API over HTTPS

First try another network (such as a phone hotspot), then click **Retry Sending Email**. If SMTP is still blocked, set up the Gmail API once:

1. In Google Cloud Console, create a project, enable **Gmail API**, configure the OAuth consent screen, and add your Gmail account as a test user if asked.
2. Create an OAuth client ID of type **Desktop app** and download its JSON file as `credentials.json` into this project folder.
3. Run `python setup_gmail_oauth.py` from the project folder and approve Gmail send access in the browser. This creates the private `gmail_token.json` file.
4. Set `EMAIL_ADDRESS` in `.env` to the same Gmail account you authorized, restart Streamlit, and retry the email.

The OAuth token and downloaded client credentials are local secrets and are excluded from Git and the ZIP package. The Gmail API sends over HTTPS and avoids SMTP ports.

If the OAuth app is left in **Testing** mode, Google expires test-user authorizations after 7 days; run `python setup_gmail_oauth.py` again when that happens. Google documents this limit for External apps in Testing mode.
