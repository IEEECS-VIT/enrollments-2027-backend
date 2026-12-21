![ieeecs-template-header](https://github.com/user-attachments/assets/c3c40c85-51a2-4a5e-82a4-c32a0223e336)

<h1 align="center">Project Name</h1>

<h4 align="center">One-line description of the project.</h4>

---

## Overview

Provide a concise description of:

- The problem being addressed  
- Why it is relevant  
- What this project aims to achieve  

---

## Architecture Overview

Provide a high-level explanation of the system design.

Include:

- Core components  
- Data flow between components  
- External integrations (if applicable)  

(Optional) Include an architecture diagram if available.

---

## Tech Stack

| Layer        | Technology Used |
|-------------|-----------------|
| Frontend    |                 |
| Backend     |                 |
| Database    |                 |
| DevOps      |                 |
| Other Tools |                 |

---

## Project Structure

Briefly describe the key directories and their purpose.

Example:

```bash
src/
├── components/
├── services/
├── utils/
├── routes/
└── main.js
```
---

## ⚙️ Setup Instructions

### 1. Clone the Repository

```bash
git clone https://github.com/IEEECS-VIT/enrollments-2027-backend.git
cd enrollments-2027-backend
```

### 2. Install Dependencies

Activate a Python 3.14 virtual environment, then install the backend dependencies.

```bash
python -m pip install -r requirements.txt
```

### 3. Configure Environment Variables

Copy [`.env.example`](.env.example) to `.env`. Set the Firebase project and credentials, and
point the app at an existing DynamoDB table. The example assumes DynamoDB Local on port 8000.

### 4. Run the Project

Load the environment before starting the app so the database layer sees the same settings.

```bash
python -m uvicorn app.main:app --reload --env-file .env --port 8001
```

---

## Docker Setup

### Build Image

```bash
docker build -t <project-name> .
```

### Run Container

```bash
docker run -p <port>:<port> <project-name>
```
---

## Git Hooks Setup

This repository uses custom Git hooks to enforce commit standards and branch discipline.

After cloning the repository, run the following command once:

```bash
git config core.hooksPath .hooks
```
This enables:
- Commit message validation
- Blocking direct pushes to `main`

---

## Environment Variables

The local Next.js frontend defaults to `http://localhost:3000`. In production set
`CORS_ORIGINS` to the actual frontend origin, for example `https://enrollments.example.org`.
Separate multiple origins with commas and omit paths and trailing slashes.

Set `FIREBASE_PROJECT_ID` and configure credentials using `GOOGLE_APPLICATION_CREDENTIALS`
(file path), `FIREBASE_CREDENTIALS_JSON` (inline secret), or Application Default Credentials.
Keep credentials out of version control.

Set `DYNAMODB_TABLE_NAME` and `AWS_REGION`. For AWS-hosted tables, remove
`DYNAMODB_ENDPOINT_URL` and the dummy keys from the example and use your AWS credentials.
Check enrollment flags before deploying. Both default to enabled and the DynamoDB
`APP_FLAGS` row takes precedence at startup.

---

## Deployment

Describe:

- Deployment platform  
- Build steps  
- Production considerations  

---

## Testing

```bash
python -m unittest discover -s tests
```

To include the DynamoDB integration test, run DynamoDB Local and set
`DYNAMODB_TEST_ENDPOINT_URL` to its loopback URL. The test creates and deletes its own
temporary table. CI runs the suite with DynamoDB Local on port 18000 for pull requests
targeting `dev` or `main`.
---

## Project Status

- 🟢 In Development  
- 🟡 Maintenance Mode  
- 🔵 Completed  
- 🔴 Archived  



