from typing import TypedDict,Optional
import ast
import json
import base64
from pydantic import BaseModel,Field,EmailStr,ValidationError,field_validator
from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.types import interrupt, Command
import os
import smtplib
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from email.message import EmailMessage
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import InMemorySaver
import streamlit as st
import uuid

load_dotenv(Path(__file__).resolve().with_name(".env"), override=True)
llm = ChatGoogleGenerativeAI(model="gemini-3.5-flash-lite")

class TravelInput(BaseModel):
    destination: str = Field(min_length=2,max_length=100,description="Travel destination")
    days: int = Field(ge=1,le=30,description="Number of travel days")
    budget: int = Field(ge=1000,description="Total travel budget in INR")
    email: EmailStr

class TravelState(TypedDict):
    destination: str
    days: int
    budget: int
    email: str
    trip_type: str
    itinerary: str
    approved: Optional[bool]
    email_sent: bool
    email_error: str

def check_budget(state: TravelState):
    print("Checking travel budget...")
    return {}

def route_trip(state: TravelState):
    if state["budget"] > 50000:
        return "luxury"
    return "budget"

def budget_trip(state: TravelState):
    print("Budget trip selected")
    return {"trip_type": "Budget"}

def luxury_trip(state: TravelState):
    print("Luxury trip selected")
    return {"trip_type": "Luxury"}

def extract_text(content):
    if isinstance(content, str):
        value = content.strip()
        # Some provider versions stringify their content-block list instead of
        # returning it as a Python list. Decode only this data representation.
        if value.startswith(("[", "{")) and "type" in value and "text" in value:
            for parser in (json.loads, ast.literal_eval):
                try:
                    decoded = parser(value)
                    if isinstance(decoded, (list, dict)):
                        return extract_text(decoded)
                except (ValueError, SyntaxError, TypeError):
                    pass
        return content

    if isinstance(content, dict):
        if content.get("type") == "text":
            return str(content.get("text", ""))
        return ""

    if isinstance(content, list):
        return "\n".join(
            part for part in (extract_text(block) for block in content) if part
        )

    return ""

def generate_itinerary(state: TravelState):
    print("Generating travel itinerary...")
    if not os.getenv("GOOGLE_API_KEY"):
        raise RuntimeError(
            "GOOGLE_API_KEY nahi mili. Project folder ki .env file me Gemini API key dalein aur app restart karein."
        )
    destination = state["destination"]
    days = state["days"]
    budget = state["budget"]
    trip_type = state["trip_type"]
    prompt = f"""
You are a careful travel planner. Create a useful, realistic itinerary using
only the information provided below.

Destination: {destination}
Trip length: {days} days
Maximum local-trip budget: INR {budget}
Category: {trip_type}
Currency: INR

Output rules:
- Return plain Markdown only. Do not return Python/JSON objects, code fences,
  or escaped characters such as literal \\n.
- Do not write the day plans as paragraphs. Use the exact day-by-day structure
  below, with short bullets for every time period.
- Include every day from Day 1 through Day {days}. Each day must have Morning,
  Afternoon, Evening, a local food suggestion, and an estimated day cost.
- Group nearby places on the same day and avoid unrealistic cross-city rushing.
- Keep the wording concise and practical. Mention when a place may be closed
  on a particular day only if you are confident; do not invent opening hours.
- Recommend budget-appropriate food and accommodation. Any prices are rough
  estimates, not live quotes; never claim a booking or availability is confirmed.
- Treat the budget as one traveller's local expenses. State clearly that travel
  to and from the destination is excluded unless the budget says otherwise.
- Give a cost breakdown whose category totals add up exactly to the final total,
  and whose final total does not exceed INR {budget}. If prices are uncertain,
  label them approximate and leave a sensible contingency.
- The day-cost amounts must add up to the final total too. Include accommodation
  in the day costs and explain this so it is not counted twice.

Required Markdown format:
# {days}-Day {trip_type} Itinerary: {destination}
## Trip overview
## Suggested stay
## Day-wise plan
### Day 1: [short area/theme]
- Morning: [activity and nearby sights]
- Afternoon: [activity]
- Evening: [activity]
- Food: [local suggestion]
- Estimated day cost: INR [amount]
(Repeat this exact section for every day.)
## Estimated budget
Use a Markdown table with category and estimated INR cost, then show the total.
## Assumptions and exclusions
"""
    response = llm.invoke(prompt)
    itinerary = extract_text(response.content).strip()
    if not itinerary:
        raise ValueError("Gemini returned an empty itinerary. Please try again.")
    print("Itinerary generated successfully")
    return {"itinerary": itinerary}

def human_approval(state: TravelState):
    print("Waiting for human approval...")
    decision = interrupt({"message": "Please review your travel itinerary",
        "itinerary": state["itinerary"]
    })
    return {"approved": decision is True}

def route_approval(state: TravelState):
    if state["approved"]:
        return "send_email"
    return "regenerate"

def send_with_gmail_api(sender: str, message: EmailMessage):
    token_path = Path(__file__).resolve().with_name("gmail_token.json")
    token = json.loads(token_path.read_text(encoding="utf-8"))

    if time.time() >= token.get("expires_at", 0) - 60:
        form = urlencode({
            "client_id": token["client_id"],
            "client_secret": token["client_secret"],
            "refresh_token": token["refresh_token"],
            "grant_type": "refresh_token",
        }).encode()
        request = Request("https://oauth2.googleapis.com/token", data=form)
        try:
            with urlopen(request, timeout=30) as response:
                refreshed = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError) as e:
            raise RuntimeError(f"Gmail OAuth token refresh failed: {e}") from e
        token["access_token"] = refreshed["access_token"]
        token["expires_at"] = time.time() + refreshed.get("expires_in", 3600)
        token_path.write_text(json.dumps(token, indent=2), encoding="utf-8")

    # The OAuth account must be the sender configured in .env.
    message.replace_header("From", sender)
    raw_message = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    request = Request(
        "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        data=json.dumps({"raw": raw_message}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token['access_token']}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            response.read()
    except HTTPError as e:
        details = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Gmail API rejected the email: {details}") from e
    except (URLError, TimeoutError) as e:
        raise RuntimeError(f"Could not reach Gmail API over HTTPS: {e}") from e

def send_email(state: TravelState):
    print("Sending approved itinerary...")
    try:
        sender = os.getenv("EMAIL_ADDRESS", "").strip()
        password = "".join(os.getenv("EMAIL_PASSWORD", "").split())
        if not sender:
            raise RuntimeError(
                "Email sender is missing. Add EMAIL_ADDRESS to .env, then restart Streamlit."
            )
        recipient = state["email"]
        msg = EmailMessage()
        msg["Subject"] = (f"Your {state['destination']} Travel Itinerary")
        msg["From"] = sender
        msg["To"] = recipient
        msg.set_content(f"""
Hello!

Your approved travel itinerary is ready.

Destination: {state['destination']}

Number of Days: {state['days']}

Budget: INR {state['budget']}

Travel Category: {state['trip_type']}

YOUR TRAVEL ITINERARY:

{state['itinerary']}

Thank you for using our AI Travel Planner.

Have a wonderful trip!
""")
        oauth_token_file = Path(__file__).resolve().with_name("gmail_token.json")
        if oauth_token_file.exists():
            send_with_gmail_api(sender, msg)
            print("Email sent successfully through Gmail API")
            return {"email_sent": True, "email_error": ""}
        if not password:
            raise RuntimeError(
                "Email needs either EMAIL_PASSWORD (a Gmail App Password) in .env or Gmail API authorization via setup_gmail_oauth.py."
            )
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
                smtp.login(sender, password)
                smtp.send_message(msg)
        except smtplib.SMTPAuthenticationError as e:
            raise RuntimeError(
                "Gmail rejected the login. Use a 16-character Google App Password (not your normal Gmail password) and check EMAIL_ADDRESS in .env."
            ) from e
        except (OSError, smtplib.SMTPException) as ssl_error:
            # Some networks block port 465; retry using Gmail's STARTTLS port.
            try:
                with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as smtp:
                    smtp.ehlo()
                    smtp.starttls()
                    smtp.ehlo()
                    smtp.login(sender, password)
                    smtp.send_message(msg)
            except smtplib.SMTPAuthenticationError as e:
                raise RuntimeError(
                    "Gmail rejected the login. Use a 16-character Google App Password (not your normal Gmail password) and check EMAIL_ADDRESS in .env."
                ) from e
            except Exception as e:
                raise RuntimeError(
                    "Your network closed Gmail SMTP on ports 465 and 587. Try another network (for example, a phone hotspot), or allow Python outbound access on those ports. "
                    "For an HTTPS alternative, set up Gmail API OAuth with credentials.json and run setup_gmail_oauth.py. "
                    f"Details: {e}"
                ) from e
        print("Email sent successfully")
        return {"email_sent": True,"email_error": ""}
    except Exception as e:
        print("Email error:", e)
        return {"email_sent": False,"email_error": str(e)}

@st.cache_resource
def build_app():
    graph = StateGraph(TravelState)
    # Register nodes
    graph.add_node("check_budget", check_budget)
    graph.add_node("budget_trip", budget_trip)
    graph.add_node("luxury_trip", luxury_trip)
    graph.add_node("generate_itinerary", generate_itinerary)
    graph.add_node("human_approval", human_approval)
    graph.add_node("send_email", send_email)
    # Starting point
    graph.add_edge(START, "check_budget")
    # Budget routing
    graph.add_conditional_edges(
        "check_budget",
        route_trip,
        {
            "budget": "budget_trip",
            "luxury": "luxury_trip"
        }
    )
    # Merge branches
    graph.add_edge("budget_trip", "generate_itinerary")
    graph.add_edge("luxury_trip", "generate_itinerary")
    # Human approval
    graph.add_edge("generate_itinerary", "human_approval")
    # Approval routing
    graph.add_conditional_edges(
        "human_approval",
        route_approval,
        {
            "send_email": "send_email",
            "regenerate":"generate_itinerary"
        }
    )
    graph.add_edge("send_email", END)
    # Create checkpointer only once
    checkpointer = InMemorySaver()
    return graph.compile(checkpointer=checkpointer)
# Reuse the same graph across Streamlit reruns
app = build_app()

st.set_page_config(page_title="AI Travel Planner",layout="wide")
st.title("AI Travel Planner Agent")
st.write(
    "Generate a personalized travel itinerary, "
    "review it and approve it to receive it by email."
)
st.subheader("Enter Your Travel Preferences")

if "thread_id" not in st.session_state:
    st.session_state.thread_id = None
if "travel_state" not in st.session_state:
    st.session_state.travel_state = None
if "pending" not in st.session_state:
    st.session_state.pending = False
if "workflow_status" not in st.session_state:
    st.session_state.workflow_status = ""

with st.form("travel_form"):
    destination = st.text_input("Destination",placeholder="e.g. Boston, London, Jaipur")
    col1, col2 = st.columns(2)
    with col1:
        days = st.number_input("Number of Days",min_value=1,max_value=30,value=4,step=1)
    with col2:
        budget = st.number_input("Total Budget (INR)",min_value=1000,value=30000,step=1000)
    email = st.text_input("Email Address",placeholder="yourname@gmail.com")
    generate = st.form_submit_button("Generate Travel Itinerary",use_container_width=True)

if generate:
    try:
        initial_state = TravelInput.model_validate({
            "destination": destination,
            "days": days,
            "budget": budget,
            "email": email
        })
        thread_id = str(uuid.uuid4())
        config = {
            "configurable": {
                "thread_id": thread_id
            }
        }
        with st.spinner("AI is planning your trip..."):
            result = app.invoke(initial_state.model_dump(),config=config)
        # Save state in Streamlit
        st.session_state.thread_id = thread_id
        st.session_state.travel_state = result
        st.session_state.pending = True
        st.session_state.workflow_status = "pending"
        st.rerun()

    except ValidationError as e:
        st.error("Please correct the following inputs:")
        for error in e.errors():
            st.error(f"{error['loc'][0]}: {error['msg']}")
    except Exception as e:
        st.error(f"Error: {e}")

if st.session_state.travel_state is not None:
    state = st.session_state.travel_state
    st.divider()
    st.subheader("Your Generated Travel Itinerary")
    col1, col2, col3 = st.columns(3)
    col1.metric("Destination",state["destination"])
    col2.metric("Number of Days",state["days"])
    col3.metric("Budget",f"₹{state['budget']:,}")
    st.info(f"Travel Category: {state['trip_type']}")
    st.markdown(state["itinerary"])

if st.session_state.pending:
    st.divider()
    st.subheader("Human Approval Required")
    st.write(
        "Please review your itinerary before "
        "allowing the agent to send the email."
    )
    col1, col2 = st.columns(2)
    config = {
        "configurable": {
            "thread_id": st.session_state.thread_id
        }
    }
    with col1:
        if st.button("Approve & Send Email",use_container_width=True):
            try:
                with st.spinner("Sending approved itinerary..."):
                    result = app.invoke(Command(resume=True),config=config)
                st.session_state.travel_state = result
                st.session_state.pending = False
                st.session_state.workflow_status = "completed"
                st.rerun()
            except Exception as e:
                st.error(f"Workflow error: {e}")
    with col2:
        if st.button("Reject Itinerary",use_container_width=True):
            try:
                result = app.invoke(Command(resume=False),config=config)
                st.session_state.travel_state = result
                st.session_state.pending = True
                st.session_state.workflow_status = "rejected"
                st.rerun()
            except Exception as e:
                st.error(f"Workflow error: {e}")

if st.session_state.workflow_status == "completed":
    state = st.session_state.travel_state
    if state["email_sent"]:
        st.success(f"Approved itinerary successfully sent to {state['email']}!")
        st.caption("If it is not in the inbox, check Spam/Junk as well.")
    else:
        st.error("Approval received, but email could not be sent.")
        st.error(state["email_error"])
        if st.button("Retry Sending Email"):
            with st.spinner("Retrying email delivery..."):
                email_result = send_email(state)
            st.session_state.travel_state = {**state, **email_result}
            st.rerun()
elif st.session_state.workflow_status == "rejected":
    st.warning("Itinerary rejected.Regenerating itinerary. No email was sent.")

if st.button("Plan Another Trip"):
    st.session_state.thread_id = None
    st.session_state.travel_state = None
    st.session_state.pending = False
    st.session_state.workflow_status = ""
    st.rerun()


