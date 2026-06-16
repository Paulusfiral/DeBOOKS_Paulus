from datetime import datetime
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(50), nullable=False)
    wallet_address = db.Column(db.String(100))

class Campaign(db.Model):
    __tablename__ = 'campaigns'
    id = db.Column(db.Integer, primary_key=True)
    blockchain_id = db.Column(db.Integer)
    creator_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    title = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text)
    creator_bio = db.Column(db.Text)
    instagram_link = db.Column(db.String(255))
    category = db.Column(db.String(100))
    location = db.Column(db.String(255))
    deadline = db.Column(db.String(100))
    image_filename = db.Column(db.String(255))
    target_amount = db.Column(db.Float)
    status = db.Column(db.String(50), default='Active')

    def is_expired(self):
        """Check if campaign deadline has passed (YYYY-MM-DD format)."""
        if not self.deadline:
            return False
        try:
            deadline_date = datetime.strptime(self.deadline, '%Y-%m-%d').date()
            return datetime.now().date() > deadline_date
        except (ValueError, TypeError):
            return False

class Donation(db.Model):
    __tablename__ = 'donations'
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'))
    donor_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    donor_name = db.Column(db.String(255))
    donor_email = db.Column(db.String(255))
    donor_phone = db.Column(db.String(100))
    book_title = db.Column(db.String(255))
    book_qty = db.Column(db.Integer)
    book_details = db.Column(db.Text)
    tx_hash = db.Column(db.String(255), nullable=True)
    shipping_status = db.Column(db.String(50), default='Pending')

    campaign = db.relationship('Campaign', backref='donations')

    @property
    def campaign_title(self):
        return self.campaign.title if self.campaign else None

class Pledge(db.Model):
    __tablename__ = 'pledges'
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'))
    donor_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    donor_name = db.Column(db.String(255))
    donor_email = db.Column(db.String(255))
    donor_phone = db.Column(db.String(100))
    book_title = db.Column(db.String(255))
    book_qty = db.Column(db.Integer)
    shipping_date = db.Column(db.String(100))
    shipping_method = db.Column(db.String(100))
    book_condition = db.Column(db.String(100))
    estimated_weight = db.Column(db.Float)
    status = db.Column(db.String(50), default='Committed')

class Transaction(db.Model):
    __tablename__ = 'transactions'
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey('campaigns.id'))
    tx_hash = db.Column(db.String(255), index=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    sender_wallet = db.Column(db.String(255))
    recipient_wallet = db.Column(db.String(255))
    amount_eth = db.Column(db.Float)
    amount_wei = db.Column(db.String(100))
    status = db.Column(db.String(50))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
