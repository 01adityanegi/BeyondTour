from datetime import datetime
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from flask_login import UserMixin
from werkzeug.security import check_password_hash
from app.extensions import db, login_manager

_ARGON2_HASHER = PasswordHasher()


# ---------------------------------------------------------------------------
# Base Model for Type Checking & Declarative Support
# ---------------------------------------------------------------------------
class BaseModel(db.Model):
    __abstract__ = True

    def __init__(self, **kwargs):
        super().__init__(**kwargs)


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------
class User(BaseModel, UserMixin):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(200), unique=True, nullable=False)
    password_hash = db.Column(db.String(256))
    role = db.Column(db.String(30), default='tourist')  # tourist | hotel_owner | local_business | guide | taxi_driver | business | admin
    auth_provider = db.Column(db.String(20), default='local')
    google_sub = db.Column(db.String(120), unique=True, index=True)
    avatar_url = db.Column(db.Text)
    email_verified = db.Column(db.Boolean, default=False)
    bio = db.Column(db.Text)
    home_city = db.Column(db.String(100))
    interests = db.Column(db.Text)  # JSON or comma-separated string
    phone_number = db.Column(db.String(20))
    is_active_account = db.Column(db.Boolean, default=True)
    suspension_reason = db.Column(db.Text)
    last_active_at = db.Column(db.DateTime, default=datetime.utcnow)
    totp_secret = db.Column(db.String(64))
    two_factor_enabled = db.Column(db.Boolean, default=False)
    two_factor_recovery_codes = db.Column(db.Text)  # JSON list of hashed one-time recovery codes
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    trips = db.relationship('Trip', backref='user', lazy='dynamic')
    reviews = db.relationship('Review', backref='user', lazy='dynamic')
    wishlist_items = db.relationship('Wishlist', backref='user', lazy='dynamic')
    community_posts = db.relationship('CommunityPost', backref='user', lazy='dynamic')

    def set_password(self, password):
        self.password_hash = _ARGON2_HASHER.hash(password)

    def check_password(self, password):
        if not self.password_hash or not password:
            return False
        if self.password_hash.startswith('$argon2'):
            try:
                valid = _ARGON2_HASHER.verify(self.password_hash, password)
            except (VerifyMismatchError, InvalidHashError):
                return False
            if valid and _ARGON2_HASHER.check_needs_rehash(self.password_hash):
                self.set_password(password)
            return valid
        # Legacy Werkzeug hash fallback: verify and transparently upgrade to Argon2id
        if check_password_hash(self.password_hash, password):
            self.set_password(password)
            return True
        return False

    @property
    def display_avatar(self):
        """Return DB avatar_url, linked provider image, or session fallback."""
        if self.avatar_url:
            return self.avatar_url
        if self.role == 'guide':
            g = Guide.query.filter_by(user_id=self.id).first()
            if g and g.profile_image:
                return g.profile_image
        elif self.role == 'taxi_driver':
            t = TaxiDriver.query.filter_by(user_id=self.id).first()
            if t and t.profile_image:
                return t.profile_image
        try:
            from flask import has_request_context, session
            from flask_login import current_user
            if has_request_context() and current_user.is_authenticated and current_user.id == self.id:
                sess_av = session.get('user_avatar_url')
                if sess_av:
                    return sess_av
        except Exception:
            pass
        return None

    def __repr__(self):
        return f'<User {self.email}>'


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# ---------------------------------------------------------------------------
# Destinations
# ---------------------------------------------------------------------------
class Destination(BaseModel):
    __tablename__ = 'destinations'
    __table_args__ = (
        db.Index('ix_destinations_district_featured', 'district', 'featured'),
        db.Index('ix_destinations_region_category', 'region', 'category'),
    )
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    slug = db.Column(db.String(200), unique=True)
    region = db.Column(db.String(20))  # kumaon | garhwal
    category = db.Column(db.String(50))  # temple | trek | lake | heritage | wildlife
    district = db.Column(db.String(100))
    lat = db.Column(db.Float)
    lng = db.Column(db.Float)
    description = db.Column(db.Text)
    cover_image_url = db.Column(db.Text)
    gallery_images = db.Column(db.Text)  # JSON array of URLs
    altitude_m = db.Column(db.Integer)
    best_time = db.Column(db.String(200))
    featured = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    hotels = db.relationship('Hotel', backref='destination', lazy='dynamic')
    reviews = db.relationship('Review',
                              primaryjoin="and_(Review.target_type=='destination', "
                                         "foreign(Review.target_id)==Destination.id)",
                              lazy='dynamic')


# ---------------------------------------------------------------------------
# Culture (Festivals & Art)
# ---------------------------------------------------------------------------
class CultureEntry(BaseModel):
    __tablename__ = 'culture_entries'
    __table_args__ = (
        db.Index('ix_culture_type_month', 'entry_type', 'month_number'),
        db.Index('ix_culture_region_district', 'region', 'district'),
    )
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(150), unique=True, index=True)
    region = db.Column(db.String(20))        # kumaon | garhwal
    entry_type = db.Column(db.String(20))    # festival | art
    category = db.Column(db.String(50), default='Religious') # Religious | Cultural | Harvest | Fair
    title = db.Column(db.String(200), nullable=False)
    subtitle = db.Column(db.String(300))
    district = db.Column(db.String(100))
    venue = db.Column(db.String(200))
    deity_or_ritual = db.Column(db.String(200))
    attendance = db.Column(db.String(150))   # e.g. "Est. 50,000+ devotees (illustrative estimate)"
    story_text = db.Column(db.Text)
    travel_tips = db.Column(db.Text)
    when_celebrated = db.Column(db.String(200))
    month_name = db.Column(db.String(50))    # January ... December
    month_number = db.Column(db.Integer)     # for sorting (1-12)
    is_happening_soon = db.Column(db.Boolean, default=False)
    cover_image_url = db.Column(db.String(500))
    gi_tag = db.Column(db.Boolean, default=False)
    unesco = db.Column(db.Boolean, default=False)
    destination_id = db.Column(db.Integer, db.ForeignKey('destinations.id'))
    video_url = db.Column(db.String(500))
    event_date = db.Column(db.String(100))
    guide_id = db.Column(db.Integer, db.ForeignKey('guides.id'), nullable=True)
    guide_name = db.Column(db.String(120))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id,
            'slug': self.slug or f'festival-{self.id}',
            'title': self.title,
            'subtitle': self.subtitle or '',
            'district': self.district or 'Uttarakhand',
            'region': self.region or 'kumaon',
            'category': self.category or 'Religious',
            'venue': self.venue or '',
            'deity_or_ritual': self.deity_or_ritual or '',
            'attendance': self.attendance or '',
            'story_text': self.story_text or '',
            'travel_tips': self.travel_tips or '',
            'when_celebrated': self.when_celebrated or '',
            'event_date': self.event_date or '',
            'month_name': self.month_name or '',
            'month_number': self.month_number or 1,
            'is_happening_soon': bool(self.is_happening_soon),
            'cover_image_url': self.cover_image_url or '',
            'video_url': self.video_url or '',
            'guide_id': self.guide_id,
            'guide_name': self.guide_name or '',
            'unesco': bool(self.unesco),
            'gi_tag': bool(self.gi_tag),
            'destination_id': self.destination_id
        }


# ---------------------------------------------------------------------------
# Food
# ---------------------------------------------------------------------------
class FoodItem(BaseModel):
    __tablename__ = 'food_items'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    region = db.Column(db.String(20))
    category = db.Column(db.String(50))  # main | sweet | snack | beverage
    description = db.Column(db.Text)
    ingredients = db.Column(db.Text)
    image_url = db.Column(db.String(500))
    where_to_try = db.Column(db.String(300))
    destination_id = db.Column(db.Integer, db.ForeignKey('destinations.id'))


# ---------------------------------------------------------------------------
# Hotels & Homestays
# ---------------------------------------------------------------------------
class Hotel(BaseModel):
    __tablename__ = 'hotels'
    __table_args__ = (
        db.Index('ix_hotels_status_district_price', 'status', 'district', 'price_min'),
        db.Index('ix_hotels_owner_id', 'owner_id'),
    )
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    name = db.Column(db.String(200), nullable=False)
    hotel_type = db.Column(db.String(20), default='homestay')  # hotel | homestay
    destination_id = db.Column(db.Integer, db.ForeignKey('destinations.id'))
    district = db.Column(db.String(100))
    price_min = db.Column(db.Integer)
    price_max = db.Column(db.Integer)
    amenities = db.Column(db.Text)       # JSON array
    images = db.Column(db.Text)          # JSON array
    cover_image_url = db.Column(db.Text)
    promo_video_url = db.Column(db.Text)
    lat = db.Column(db.Float)
    lng = db.Column(db.Float)
    host_story = db.Column(db.Text)
    host_name = db.Column(db.String(120))
    rating = db.Column(db.Float, default=0.0)
    review_count = db.Column(db.Integer, default=0)
    featured = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(30), default='pending')  # pending | approved | live | rejected | suspended | changes_requested
    admin_note = db.Column(db.Text)
    rejection_reason = db.Column(db.Text)
    # ID Verification (Safety Module)
    id_document_url = db.Column(db.String(500))   # Private/signed URL
    verification_status = db.Column(db.String(20), default='pending')  # pending | approved | rejected | reupload_requested
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# ---------------------------------------------------------------------------
# Guides
# ---------------------------------------------------------------------------
class Guide(BaseModel):
    __tablename__ = 'guides'
    __table_args__ = (
        db.Index('ix_guides_status_district_rating', 'status', 'district', 'rating'),
        db.Index('ix_guides_user_id', 'user_id'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    name = db.Column(db.String(120), nullable=False)
    specialties = db.Column(db.Text)   # JSON array
    languages = db.Column(db.Text)     # JSON array
    bio = db.Column(db.Text)
    daily_rate = db.Column(db.Integer)
    region = db.Column(db.String(20))
    district = db.Column(db.String(100))
    districts_served = db.Column(db.String(200))
    profile_image = db.Column(db.Text)
    gallery_images = db.Column(db.Text)  # JSON array of URLs
    promo_video_url = db.Column(db.Text)
    availability_dates = db.Column(db.Text)  # JSON array of booked ISO dates
    rating = db.Column(db.Float, default=0.0)
    review_count = db.Column(db.Integer, default=0)
    verified = db.Column(db.Boolean, default=False)
    featured = db.Column(db.Boolean, default=False)
    years_experience = db.Column(db.Integer, default=1)
    status = db.Column(db.String(30), default='pending')  # pending | approved | live | rejected | suspended | changes_requested
    admin_note = db.Column(db.Text)
    rejection_reason = db.Column(db.Text)
    # ID Verification (Safety Module)
    id_document_url = db.Column(db.String(500))   # Private/signed URL
    verification_status = db.Column(db.String(20), default='pending')  # pending | approved | rejected | reupload_requested


# ---------------------------------------------------------------------------
# Trips (AI-generated itineraries)
# ---------------------------------------------------------------------------
class Trip(BaseModel):
    __tablename__ = 'trips'
    __table_args__ = (
        db.Index('ix_trips_user_created', 'user_id', 'created_at'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    title = db.Column(db.String(300))
    itinerary_json = db.Column(db.Text)  # Gemini-generated JSON
    days = db.Column(db.Integer)
    budget = db.Column(db.Integer)
    group_type = db.Column(db.String(30))
    interests = db.Column(db.Text)        # JSON array
    start_city = db.Column(db.String(100))
    start_date = db.Column(db.Date)
    end_date = db.Column(db.Date)
    status = db.Column(db.String(20), default='draft')  # draft | confirmed | completed
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# ---------------------------------------------------------------------------
# Reviews
# ---------------------------------------------------------------------------
class Review(BaseModel):
    __tablename__ = 'reviews'
    __table_args__ = (
        db.Index('ix_reviews_target_created', 'target_type', 'target_id', 'created_at'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    target_type = db.Column(db.String(30))  # destination | hotel | guide
    target_id = db.Column(db.Integer)
    rating = db.Column(db.Integer)  # 1-5
    comment = db.Column(db.Text)
    images = db.Column(db.Text)  # JSON array
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# ---------------------------------------------------------------------------
# Wishlist
# ---------------------------------------------------------------------------
class Wishlist(BaseModel):
    __tablename__ = 'wishlist'
    __table_args__ = (
        db.Index('ix_wishlist_user_target', 'user_id', 'target_type', 'target_id'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    target_type = db.Column(db.String(30))
    target_id = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# ---------------------------------------------------------------------------
# Community Posts
# ---------------------------------------------------------------------------
class CommunityPost(BaseModel):
    __tablename__ = 'community_posts'
    __table_args__ = (
        db.Index('ix_community_district_created', 'district_tag', 'created_at'),
        db.Index('ix_community_user_created', 'user_id', 'created_at'),
        db.Index('ix_community_flagged_created', 'is_flagged', 'created_at'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    title = db.Column(db.String(220))
    content = db.Column(db.Text, nullable=False)
    media_type = db.Column(db.String(30), default='photo')  # photo | video | youtube | youtube_shorts | instagram | blog
    media_url = db.Column(db.Text)                          # URL or data URL for photo/video/embed
    images = db.Column(db.Text)                            # JSON array of photo URLs
    district_tag = db.Column(db.String(100))               # e.g. Nainital, Almora
    destination_tag = db.Column(db.String(200))
    instagram_shortcode = db.Column(db.String(100))
    youtube_id = db.Column(db.String(100))                 # YouTube video or Shorts ID
    video_format = db.Column(db.String(20), default='16:9') # '16:9' (YouTube Video) | '9:16' (YouTube Shorts)
    aspect_ratio = db.Column(db.String(20), default='4:5') # '4:5' (Instagram Portrait) | '1:1' (Instagram Square) | '16:9' | '9:16'
    likes_count = db.Column(db.Integer, default=0)
    views_count = db.Column(db.Integer, default=0)
    is_hidden = db.Column(db.Boolean, default=False)
    is_flagged = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    comments = db.relationship('Comment', backref='post', lazy='dynamic')
    likes = db.relationship('PostLike', backref='post', lazy='dynamic')

    @property
    def thumbnail_url(self):
        if self.youtube_id:
            return f"https://img.youtube.com/vi/{self.youtube_id}/hqdefault.jpg"
        if self.images:
            try:
                import json as _json
                imgs = _json.loads(self.images)
                if imgs and isinstance(imgs, list) and len(imgs) > 0 and imgs[0]:
                    return imgs[0]
            except Exception:
                pass
        if self.media_url and any(self.media_url.lower().endswith(ext) for ext in ('.jpg', '.jpeg', '.png', '.webp', '.avif')):
            return self.media_url
        district_thumbs = {
            'nainital': '/static/images/Nanital/lakenanital.png',
            'almora': '/static/images/destinations/binsar.jpg',
            'pithoragarh': '/static/images/destinations/munsiyari.jpg',
            'uttarkashi': '/static/images/destinations/rishikesh.jpg',
        }
        tag = (self.district_tag or 'nainital').lower()
        for k, v in district_thumbs.items():
            if k in tag:
                return v
        return '/static/images/Nanital/lakenanital.png'


class Comment(BaseModel):
    __tablename__ = 'comments'
    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('community_posts.id'))
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    content = db.Column(db.Text, nullable=False)
    is_hidden = db.Column(db.Boolean, default=False)
    is_flagged = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref='user_comments')


class PostLike(BaseModel):
    __tablename__ = 'post_likes'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey('community_posts.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint('user_id', 'post_id', name='uq_user_post_like'),)


# ---------------------------------------------------------------------------
# Bookings
# ---------------------------------------------------------------------------
class Booking(BaseModel):
    __tablename__ = 'bookings'
    __table_args__ = (
        db.Index('ix_bookings_target_status_created', 'target_type', 'target_id', 'status', 'created_at'),
        db.Index('ix_bookings_user_created', 'user_id', 'created_at'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    target_type = db.Column(db.String(20))  # hotel | guide | taxi
    target_id = db.Column(db.Integer)
    check_in = db.Column(db.Date)
    check_out = db.Column(db.Date)
    guests = db.Column(db.Integer, default=1)
    total_amount = db.Column(db.Integer)
    advance_amount = db.Column(db.Integer, default=0)       # Min ₹500, Max 50% of total_amount
    commission_amount = db.Column(db.Integer, default=0)    # 10% BeyondTour platform fee
    net_payout = db.Column(db.Integer, default=0)           # 90% payout to provider
    status = db.Column(db.String(20), default='pending')    # pending | confirmed | declined | cancelled
    message = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', foreign_keys=[user_id])


# ---------------------------------------------------------------------------
# Taxi Drivers (Mountain Cabs, SUVs & Local Transfers)
# ---------------------------------------------------------------------------
class TaxiDriver(BaseModel):
    __tablename__ = 'taxi_drivers'
    __table_args__ = (
        db.Index('ix_taxi_status_district_verified', 'status', 'district', 'verified'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)
    name = db.Column(db.String(120), nullable=False)
    vehicle_type = db.Column(db.String(50), default='SUV')  # Sedan | SUV | 4x4 | Tempo Traveller
    vehicle_model = db.Column(db.String(120), default='Mahindra Bolero / Innova')
    vehicle_number = db.Column(db.String(30))
    seating_capacity = db.Column(db.Integer, default=6)
    region = db.Column(db.String(20), default='kumaon')  # kumaon | garhwal
    district = db.Column(db.String(100), default='Nainital')
    routes_covered = db.Column(db.Text)  # Comma-separated or JSON routes
    rate_per_day = db.Column(db.Integer, default=2800)
    rate_per_km = db.Column(db.Integer, default=18)
    years_experience = db.Column(db.Integer, default=5)
    languages = db.Column(db.String(150), default='Hindi, English')
    rating = db.Column(db.Float, default=4.8)
    trips_completed = db.Column(db.Integer, default=25)
    features = db.Column(db.String(200), default='AC, Roof Carrier, Hill Assist')
    phone = db.Column(db.String(30))
    bio = db.Column(db.Text)
    profile_image = db.Column(db.Text)
    vehicle_image = db.Column(db.Text)
    promo_video_url = db.Column(db.Text)
    verified = db.Column(db.Boolean, default=False)
    featured = db.Column(db.Boolean, default=False)
    is_available = db.Column(db.Boolean, default=True)
    status = db.Column(db.String(30), default='pending')  # pending | approved | live | rejected | suspended
    verification_status = db.Column(db.String(20), default='pending')
    rejection_reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', foreign_keys=[user_id])


# ---------------------------------------------------------------------------
# Local Businesses (Shops, Cafes, Craft Studios)
# ---------------------------------------------------------------------------
class LocalBusiness(BaseModel):
    __tablename__ = 'local_businesses'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)
    name = db.Column(db.String(160), nullable=False)
    category = db.Column(db.String(80), default='Craft Shop')  # Craft Shop | Cafe | Organic Store | Gear Rental
    region = db.Column(db.String(20), default='kumaon')
    district = db.Column(db.String(100), default='Almora')
    address = db.Column(db.String(300))
    description = db.Column(db.Text)
    cover_image_url = db.Column(db.Text)
    gallery_images = db.Column(db.Text)  # JSON array of URLs
    promo_video_url = db.Column(db.Text)
    verified = db.Column(db.Boolean, default=False)
    featured = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(30), default='pending')  # pending | approved | live | rejected | suspended
    verification_status = db.Column(db.String(20), default='pending')
    rejection_reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', foreign_keys=[user_id])


# ---------------------------------------------------------------------------
# Private Verification Documents (Stored outside static/ — Admin signed URLs only)
# ---------------------------------------------------------------------------
class VerificationDocument(BaseModel):
    __tablename__ = 'verification_documents'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    provider_type = db.Column(db.String(30), nullable=False)  # guide | taxi | hotel | local_business
    target_id = db.Column(db.Integer, nullable=False, index=True)
    doc_type = db.Column(db.String(50), nullable=False)  # govt_id | guide_license | taxi_permit_rc | homestay_reg | business_reg
    stored_filename = db.Column(db.String(255), nullable=False)
    original_filename = db.Column(db.String(255))
    mime_type = db.Column(db.String(80), nullable=False)
    file_size = db.Column(db.Integer, default=0)
    file_data = db.Column(db.LargeBinary)  # Stored in DB so Vercel serverless can always serve it
    status = db.Column(db.String(30), default='pending')  # pending | approved | rejected | reupload_requested
    rejection_reason = db.Column(db.Text)
    ai_status = db.Column(db.String(30), default='pending')  # pending | valid | needs_review | invalid | unavailable
    ai_confidence = db.Column(db.Integer)
    ai_detected_type = db.Column(db.String(120))
    ai_summary = db.Column(db.Text)
    ai_issues = db.Column(db.Text)  # JSON-encoded list of issues flagged by AI
    ai_checked_at = db.Column(db.DateTime, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', foreign_keys=[user_id])
    reviewer = db.relationship('User', foreign_keys=[reviewed_by])


# ---------------------------------------------------------------------------
# In-App Notifications
# ---------------------------------------------------------------------------
class Notification(BaseModel):
    __tablename__ = 'notifications'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(30), default='verification')
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', foreign_keys=[user_id])


# ---------------------------------------------------------------------------
# In-Site Guide Messaging (Traveler <-> Guide, strictly on Beyond Tour)
# ---------------------------------------------------------------------------
class GuideMessage(BaseModel):
    __tablename__ = 'guide_messages'
    id = db.Column(db.Integer, primary_key=True)
    guide_id = db.Column(db.Integer, db.ForeignKey('guides.id'), nullable=False, index=True)
    traveler_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    sender_role = db.Column(db.String(20), nullable=False)  # traveler | guide
    message = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    guide = db.relationship('Guide', backref=db.backref('messages', lazy='dynamic'))
    traveler = db.relationship('User', foreign_keys=[traveler_id])
    sender = db.relationship('User', foreign_keys=[sender_id])


# ---------------------------------------------------------------------------
# In-Site Taxi Driver Messaging (Traveler <-> Driver, strictly on Beyond Tour)
# ---------------------------------------------------------------------------
class TaxiMessage(BaseModel):
    __tablename__ = 'taxi_messages'
    id = db.Column(db.Integer, primary_key=True)
    taxi_id = db.Column(db.Integer, db.ForeignKey('taxi_drivers.id'), nullable=False, index=True)
    traveler_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    sender_role = db.Column(db.String(20), nullable=False)  # traveler | driver
    message = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    taxi = db.relationship('TaxiDriver', backref=db.backref('messages', lazy='dynamic'))
    traveler = db.relationship('User', foreign_keys=[traveler_id])
    sender = db.relationship('User', foreign_keys=[sender_id])


# ---------------------------------------------------------------------------
# Site Content (Editable copy strings for non-technical tourism board staff)
# ---------------------------------------------------------------------------
class SiteContent(BaseModel):
    __tablename__ = 'site_content'
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(100), unique=True, nullable=False, index=True)
    value = db.Column(db.Text, nullable=False)
    description = db.Column(db.String(255))
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ---------------------------------------------------------------------------
# Audit Logs (Accountability and governance tracking)
# ---------------------------------------------------------------------------
class AuditLog(BaseModel):
    __tablename__ = 'audit_logs'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    action = db.Column(db.String(50), nullable=False) # create | update | delete | approve | request_changes | hide | restore | sos_trigger | id_verify
    target_type = db.Column(db.String(50), nullable=False) # destination | culture | food | hotel | guide | post | comment | site_content | sos | verification
    target_id = db.Column(db.Integer)
    reason = db.Column(db.Text)
    details = db.Column(db.Text)
    ip_address = db.Column(db.String(64))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref='audit_logs')


# ===========================================================================
# NEW TABLES — Weather, Crowd, Safety, Fair-Price (BeyondTour SIH 2024)
# ===========================================================================

# ---------------------------------------------------------------------------
# Weather Cache — stores OpenWeatherMap One Call API responses
# ---------------------------------------------------------------------------
class WeatherCache(BaseModel):
    __tablename__ = 'weather_cache'
    id = db.Column(db.Integer, primary_key=True)
    location_key = db.Column(db.String(100), unique=True, nullable=False, index=True)
    lat = db.Column(db.Float, nullable=False)
    lng = db.Column(db.Float, nullable=False)
    forecast_json = db.Column(db.Text, nullable=False)   # Full OWM One Call response
    fetched_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def __repr__(self):
        return f'<WeatherCache {self.location_key}>'


# ---------------------------------------------------------------------------
# Destination Baseline — admin-curated seasonality crowd tiers
# ---------------------------------------------------------------------------
class DestinationBaseline(BaseModel):
    __tablename__ = 'destination_baselines'
    id = db.Column(db.Integer, primary_key=True)
    destination_id = db.Column(db.Integer, db.ForeignKey('destinations.id'), nullable=False)
    month = db.Column(db.Integer, nullable=False)           # 1–12
    day_type = db.Column(db.String(10), nullable=False)     # weekday | weekend
    expected_tier = db.Column(db.Integer, nullable=False)   # 1 (very quiet) to 5 (very crowded)

    destination = db.relationship('Destination', backref='baselines')

    __table_args__ = (
        db.UniqueConstraint('destination_id', 'month', 'day_type',
                            name='uq_dest_month_daytype'),
    )


# ---------------------------------------------------------------------------
# Crowd Signals — real-time community check-in signals
# ---------------------------------------------------------------------------
class CrowdSignal(BaseModel):
    __tablename__ = 'crowd_signals'
    id = db.Column(db.Integer, primary_key=True)
    destination_id = db.Column(db.Integer, db.ForeignKey('destinations.id'), nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)
    source = db.Column(db.String(30), default='community_post')  # community_post | check_in | manual
    weight = db.Column(db.Float, default=1.0)

    destination = db.relationship('Destination', backref='crowd_signals')


# ---------------------------------------------------------------------------
# Emergency Contacts — user's saved contacts for SOS alerts
# ---------------------------------------------------------------------------
class EmergencyContact(BaseModel):
    __tablename__ = 'emergency_contacts'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    relation = db.Column(db.String(50))   # parent | spouse | friend | sibling | other

    user = db.relationship('User', backref='emergency_contacts')


# ---------------------------------------------------------------------------
# SOS Alerts — physical safety distress triggers
# ---------------------------------------------------------------------------
class SosAlert(BaseModel):
    __tablename__ = 'sos_alerts'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    lat = db.Column(db.Float)
    lng = db.Column(db.Float)
    district = db.Column(db.String(100))
    timestamp = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    status = db.Column(db.String(20), default='active')   # active | resolved | false_alarm
    resolved_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    resolved_at = db.Column(db.DateTime)
    notes = db.Column(db.Text)

    user = db.relationship('User', foreign_keys=[user_id], backref='sos_alerts')
    resolver = db.relationship('User', foreign_keys=[resolved_by])


# ---------------------------------------------------------------------------
# Price Bands — computed fair-price ranges per category/district
# ---------------------------------------------------------------------------
class PriceBand(BaseModel):
    __tablename__ = 'price_bands'
    id = db.Column(db.Integer, primary_key=True)
    category = db.Column(db.String(30), nullable=False)    # hotel | guide | taxi
    district = db.Column(db.String(100), nullable=False)
    median_price = db.Column(db.Float)
    iqr_low = db.Column(db.Float)    # lower fence: Q1 - 1.5×IQR
    iqr_high = db.Column(db.Float)   # upper fence: Q3 + 1.5×IQR
    sample_count = db.Column(db.Integer, default=0)
    computed_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('category', 'district', name='uq_pricebands_cat_district'),
    )


# ---------------------------------------------------------------------------
# Idempotency Keys — prevent duplicate bookings/payments/jobs on retries
# ---------------------------------------------------------------------------
class IdempotencyKey(BaseModel):
    __tablename__ = 'idempotency_keys'
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(128), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    scope = db.Column(db.String(80), nullable=False)
    request_hash = db.Column(db.String(64), nullable=False)
    response_status = db.Column(db.Integer, nullable=False, default=200)
    response_body = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'scope', 'key', name='uq_idempotency_user_scope_key'),
    )


# ---------------------------------------------------------------------------
# Serverless Background Jobs — status, retries with backoff, DLQ & SOS priority
# ---------------------------------------------------------------------------
class BackgroundJob(BaseModel):
    __tablename__ = 'background_jobs'
    id = db.Column(db.Integer, primary_key=True)
    job_type = db.Column(db.String(50), nullable=False, index=True)   # ai_itinerary | media_process | email | sms | sos_dispatch
    priority = db.Column(db.String(20), nullable=False, default='normal', index=True)  # high | normal
    status = db.Column(db.String(20), nullable=False, default='queued', index=True)    # queued | running | completed | retrying | dead_letter
    payload_json = db.Column(db.Text)
    result_json = db.Column(db.Text)
    attempts = db.Column(db.Integer, default=0)
    max_attempts = db.Column(db.Integer, default=3)
    next_retry_at = db.Column(db.DateTime)
    last_error = db.Column(db.Text)
    idempotency_key = db.Column(db.String(128), index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
