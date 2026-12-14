from datetime import date
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator
from ap2.sdk.generated.open_checkout_mandate import OpenCheckoutMandate

class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')

class SourceReference(StrictModel):
    url: str = Field(pattern=r'^https://',max_length=1000)
    label: str = Field(min_length=1,max_length=200)
    checked_at: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')

class ProductIdentity(StrictModel):
    brand: str = Field(min_length=1,max_length=100)
    identifiers: dict[str,str]
    configuration: dict[str,str] = Field(min_length=1)
    sources: list[SourceReference] = Field(min_length=1,max_length=10)
    reference_id: str = Field(min_length=1,max_length=100)

    @model_validator(mode='after')
    def valid_identifiers(self):
        from b2b_poc.product_identity import identifiers
        if not self.identifiers or identifiers(self.identifiers)!=self.identifiers:raise ValueError('Invalid product identity identifiers')
        return self

class Requirement(StrictModel):
    id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,40}$')
    category: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=100)
    qty: int = Field(strict=True, ge=1, le=1000)
    specifications: dict[str, str | int | float | bool] = Field(default_factory=dict)
    product_identity: ProductIdentity | None = None
    acceptable_item_ids: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode='after')
    def canonical_dimensions(self):
        aliases={'min_height_cm':'desk_height_min_cm','max_height_cm':'desk_height_max_cm','height_min_cm':'desk_height_min_cm','height_max_cm':'desk_height_max_cm'} if self.category=='desks' else {}
        for old,new in aliases.items():
            if old in self.specifications:
                value=self.specifications.pop(old)
                if new in self.specifications and self.specifications[new]!=value:raise ValueError('Conflicting dimensions')
                self.specifications[new]=value
        return self


class Scope(StrictModel):
    requirements: list[Requirement] = Field(default_factory=list, max_length=20)

    desks: int = Field(default=0, strict=True, ge=0, le=50)
    chairs: int = Field(default=0, strict=True, ge=0, le=50)
    allowed_merchant_ids: list[Literal['dutch_office_store','tulip_office_store']] | None = None
    purchase_mode: Literal['immediate','price_watch'] = 'immediate'
    search_until: date | None = None
    trigger_total_minor: int | None = Field(default=None, strict=True, gt=0)
    budget_minor: int | None = Field(default=None, strict=True, gt=0, le=100000000)
    delivery_address: str = Field(default='', max_length=300)
    shipping_address: dict | None = None
    delivery_by: date | None = None
    height_adjustable: bool = True
    lumbar_support: bool = True
    desk_colour: Literal['any','white','black','oak','walnut'] = 'any'
    chair_colour: Literal['any','black','grey','blue','white'] = 'any'
    chair_use: Literal['office_task','any'] = 'office_task'
    delivery_country: Literal['NL','DE'] = 'NL'
    currency: Literal['EUR'] = 'EUR'
    payment_method: Literal['demo_card'] = 'demo_card'
    substitutions: Literal[False] = False
    partial_delivery: Literal[False] = False

    @model_validator(mode='after')
    def bounded_trigger(self):
        if self.budget_minor and self.trigger_total_minor and self.trigger_total_minor>self.budget_minor:
            raise ValueError('Price trigger cannot exceed the approved budget')
        if self.search_until and self.delivery_by and self.search_until>self.delivery_by:
            raise ValueError('Search deadline must not be later than delivery deadline')
        return self

    @field_serializer('delivery_by','search_until')
    def serialize_delivery_date(self, value):
        return value.isoformat() if value else None

class Selection(StrictModel):
    merchant_id: Literal['dutch_office_store', 'tulip_office_store']
    items: dict[str, str] = Field(default_factory=dict)
    desk_id: str | None = None
    chair_id: str | None = None

class Policy(StrictModel):
    mandate_id: str
    buyer: Literal['Delta Works'] = 'Delta Works'
    scope: Scope
    selections: list[Selection] = Field(min_length=1, max_length=2)
    max_orders: Literal[1] = 1

class OfficeOpenCheckoutMandate(OpenCheckoutMandate):
    # Legacy schema for historical mandates only. Never issue new mandates
    # with this extension; application agreements now live outside AP2.
    office_policy: Policy

class Line(StrictModel):
    item_id: str
    qty: int = Field(strict=True, gt=0)


def requirements(scope):
    if scope.requirements:
        return scope.requirements
    # Read old demonstration sessions without rewriting their signed mandates.
    result = []
    if scope.desks:
        result.append(Requirement(id='desks',category='desks',name='Desks',qty=scope.desks,
            specifications={'height_adjustable':scope.height_adjustable, **({'colour':scope.desk_colour} if scope.desk_colour!='any' else {})}))
    if scope.chairs:
        result.append(Requirement(id='chairs',category='chairs',name='Office chairs',qty=scope.chairs,
            specifications={'lumbar_support':scope.lumbar_support, **({'chair_use':scope.chair_use} if scope.chair_use!='any' else {}), **({'colour':scope.chair_colour} if scope.chair_colour!='any' else {})}))
    return result


def selection_items(selection):
    return selection.items or {k:v for k,v in [('desks',selection.desk_id),('chairs',selection.chair_id)] if v}


def specification_matches(product, requirement):
    if product['category'] != requirement.category or product['stock'] < requirement.qty:
        return False
    if requirement.acceptable_item_ids and product['item_id'] not in requirement.acceptable_item_ids:
        return False
    if requirement.product_identity:
        actual=product.get('product_identity')
        if not actual:return False
        actual=ProductIdentity.model_validate(actual);expected_identity=requirement.product_identity
        if actual.brand.casefold()!=expected_identity.brand.casefold():return False
        for kind,value in expected_identity.identifiers.items():
            other=actual.identifiers.get(kind,'')
            if (other.zfill(14)!=value.zfill(14) if kind=='gtin' else other!=value):return False
        if any(actual.configuration.get(k)!=v for k,v in expected_identity.configuration.items()):return False
    for name, expected in requirement.specifications.items():
        actual = product['specifications'].get(name)
        if actual is None:
            return False
        if name == 'max_load_kg':
            if actual < expected:return False
        elif actual != expected:
            return False
    return True


def missing_specifications(requirement):
    if requirement.product_identity:return []  # Exact source-backed configuration; extra stated criteria still match strictly.
    required = {'desks':['width_cm','depth_cm','height_adjustable'],
                'chairs':['seat_height_min_cm','seat_height_max_cm','seat_depth_cm','max_load_kg','chair_use']}
    keys=list(required.get(requirement.category,[]))
    if requirement.category=='desks' and requirement.specifications.get('height_adjustable'):
        keys += ['desk_height_min_cm','desk_height_max_cm']
    if requirement.category=='chairs' and requirement.specifications.get('chair_use')=='office_task':
        keys += ['lumbar_support','adjustable_armrests']
    return [key for key in keys if key not in requirement.specifications]
