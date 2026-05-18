from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, model_validator


class Operations(str, Enum):
    CREATE_REPORT = "CREATE_REPORT"
    FETCH_UPDATED_OFFERS = "FETCH_UPDATED_OFFERS"
    SUBMIT_FOR_MARKETER_REVIEW = "SUBMIT_FOR_MARKETER_REVIEW"


class OfferExpiryReportToolInput(BaseModel):
    cache_key: Optional[str] = Field(
        default=None,
        description="The cache key against which the offer details were saved.",
    )
    offer_expiry_report_number: Optional[str] = Field(
        default=None,
        description="This is the offerExpiryReportNumber present in the request, which is used to fetch the report from PPM",
    )
    operation: Operations = Field(
        description="The operation/action to be performed by the Offer Expiry Report Tool.",
    )


class OfferDetailsModel(BaseModel):
    productName: Optional[str] = Field(...)
    offerName: str = Field(..., alias="name")
    offerId: str = Field(...)
    offerType: str = Field(...)
    region: str = Field(...)
    marketerId: Optional[str] = Field(None)
    startDate: str = Field(..., alias="effectiveStartDate")
    endDate: str = Field(..., alias="effectiveEndDate")
    # TODO: Add logic to correctly get the max end date
    maxEndDate: str = Field(..., alias="effectiveEndDate")

    @model_validator(mode="before")
    @classmethod
    def normalize_offer_attributes(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "offerId" not in data:
                data["offerId"] = data.get("priceListEntryNumber") or data.get(
                    "promotionEntryNumber"
                )
            if "region" not in data:
                data["region"] = data.get("priceListDTO", {}).get(
                    "region", ""
                ) or data.get("promotionDTO", {}).get("region", "")
            if "offerType" not in data:
                data["offerType"] = (
                    "PRICE_LIST_ENTRY"
                    if data.get("priceListEntryNumber") is not None
                    else "PROMOTION_ENTRY"
                )
        return data


class CreateOfferExpiryReportRequestPayload(BaseModel):
    name: str = Field(None)
    offerDetails: List[OfferDetailsModel] = Field(..., alias="offer_details")
