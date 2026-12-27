from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    # not EmailStr: it lowercases domains and rejects .local/.test emails Laravel accepted.
    # 255 is the column's length; the login throttle keeps emails in memory, so they must be short
    email: str = Field(max_length=255)
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
