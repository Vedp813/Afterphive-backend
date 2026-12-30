import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Optional

from config.db.mongo_db import (
    conversations_collection,
    matches_collection,
    messages_collection,
    swipes_collection,
    users_collection,
)
from config.log.logger import logger
from service.v1.hobbies.catalog import clean_hobby_list, emoji_for_hobby
from service.v1.location.cities import build_city_geo_fields, normalize_city_display

STARTER_PROFILES: List[Dict[str, Any]] = [
    {
        "id": "demo_aarav_badminton",
        "email": "aarav@demo.afterphive.app",
        "name": "Aarav Mehta",
        "city": "Bengaluru · Indiranagar",
        "bio": "Free after 6 PM most weekdays! Always down for fast badminton rallies or an easy 5K evening walk + filter coffee.",
        "hobbies": ["Badminton", "Evening Walk", "Coffee & Walk", "Pickleball"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous"],
        "avatar_emoji": "🏸",
        "avatar_color": "#2EE59D",
        "welcome_reply": "Hey! Awesome match — are you up for a badminton session or an evening walk this week?",
    },
    {
        "id": "demo_maya_walk",
        "email": "maya@demo.afterphive.app",
        "name": "Maya Nair",
        "city": "Bengaluru · Koramangala",
        "bio": "Golden-hour walker, amateur street photographer & board game nerd. Looking for chill post-work walking buddies!",
        "hobbies": ["Evening Walk", "Photography", "Board Games", "Coffee & Walk", "Yoga"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "🚶",
        "avatar_color": "#FF9F43",
        "welcome_reply": "Hi there! Always happy to meet another evening-walk & hobby buddy. What's your favorite spot after 5?",
    },
    {
        "id": "demo_rohan_football",
        "email": "rohan@demo.afterphive.app",
        "name": "Rohan Kapoor",
        "city": "Mumbai · Bandra",
        "bio": "Organizing 5v5 turf football & evening badminton doubles! Beginners and regulars equally welcome.",
        "hobbies": ["Football", "Badminton", "Running", "Gym Buddy", "Cricket"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "⚽",
        "avatar_color": "#38BDF8",
        "welcome_reply": "Yo! Let's hit the turf or badminton court soon — when do you usually wrap up work?",
    },
    {
        "id": "demo_priya_chess",
        "email": "priya@demo.afterphive.app",
        "name": "Priya Sharma",
        "city": "Bengaluru · HSR Layout",
        "bio": "1300 rapid on chess, love Catan & evening park walks to unwind after coding all day.",
        "hobbies": ["Chess", "Board Games", "Evening Walk", "Coding & Side Projects", "Table Tennis"],
        "skill_level": "Beginner Friendly",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "♟️",
        "avatar_color": "#A78BFA",
        "welcome_reply": "Hey! Down for an over-the-board chess game at a cafe or an evening walk?",
    },
    {
        "id": "demo_kabir_guitar",
        "email": "kabir@demo.afterphive.app",
        "name": "Kabir Verma",
        "city": "Delhi · Hauz Khas",
        "bio": "Acoustic guitar jammers, weekend cyclists & sunset runners — let's build an after-5 crew!",
        "hobbies": ["Guitar & Jamming", "Cycling", "Running", "Evening Walk", "Foodie Walks"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Early Mornings (6–8 AM)", "Weekends", "Weekday Evenings (5–9 PM)"],
        "avatar_emoji": "🎸",
        "avatar_color": "#FB7185",
        "welcome_reply": "Hey! Stoked we matched — do you feel like a weekend ride/walk or an acoustic jam?",
    },
    {
        "id": "demo_zara_pickleball",
        "email": "zara@demo.afterphive.app",
        "name": "Zara Khan",
        "city": "Bengaluru · Indiranagar",
        "bio": "Obsessed with Pickleball & Badminton lately! Also love sketching in parks on Sunday afternoons.",
        "hobbies": ["Pickleball", "Badminton", "Tennis", "Sketching & Art", "Coffee & Walk"],
        "skill_level": "Beginner Friendly",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "🏓",
        "avatar_color": "#FBBF24",
        "welcome_reply": "Yay! Have you tried pickleball yet or are you team badminton? Let's book a court!",
    },
    {
        "id": "demo_dev_hoops",
        "email": "dev@demo.afterphive.app",
        "name": "Dev Patel",
        "city": "Ahmedabad · Navrangpura",
        "bio": "Half-court basketball at 6:30 PM, co-op gaming late evening, and weekend hikes.",
        "hobbies": ["Basketball", "Co-op Gaming", "Hiking", "Badminton", "Gym Buddy"],
        "skill_level": "Competitive",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "🏀",
        "avatar_color": "#F97316",
        "welcome_reply": "Let's go! Always looking for one more player after 6 PM. What games/sports are you playing this week?",
    },
    {
        "id": "demo_ananya_run",
        "email": "ananya@demo.afterphive.app",
        "name": "Ananya Iyer",
        "city": "Chennai · Adyar",
        "bio": "Easy-pace 5K runner, book club regular & evening beach walker. Zero pressure, good conversations!",
        "hobbies": ["Running", "Evening Walk", "Book Club", "Yoga", "Badminton"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Early Mornings (6–8 AM)", "Weekday Evenings (5–9 PM)"],
        "avatar_emoji": "🏃",
        "avatar_color": "#34D399",
        "welcome_reply": "Hi! Would love a chill evening walk or easy 5K run sometime this week!",
    },
    {
        "id": "demo_vikram_cricket",
        "email": "vikram@demo.afterphive.app",
        "name": "Vikram Desai",
        "city": "Mumbai · Powai",
        "bio": "Box cricket under floodlights at 7 PM, beach volleyball on Saturdays, and quick table tennis matches after work.",
        "hobbies": ["Cricket", "Volleyball", "Table Tennis", "Football", "Evening Walk"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "🏏",
        "avatar_color": "#0EA5E9",
        "welcome_reply": "Hey! We play box cricket and volleyball almost every week — want to jump into our next evening slot?",
    },
    {
        "id": "demo_sana_volleyball",
        "email": "sana@demo.afterphive.app",
        "name": "Sana Sheikh",
        "city": "Bengaluru · JP Nagar",
        "bio": "Outdoor court volleyball & badminton enthusiast! Always down for iced matcha & evening park laps afterwards.",
        "hobbies": ["Volleyball", "Badminton", "Pickleball", "Coffee & Walk", "Skating"],
        "skill_level": "Beginner Friendly",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "🏐",
        "avatar_color": "#EC4899",
        "welcome_reply": "Hey! So glad we matched — down for an evening volleyball or badminton rally soon?",
    },
    {
        "id": "demo_arjun_tennis",
        "email": "arjun@demo.afterphive.app",
        "name": "Arjun Malhotra",
        "city": "Delhi · Saket",
        "bio": "Clay-court tennis & pickleball rallies after 6 PM. Weekend morning swimmer and trivia night regular!",
        "hobbies": ["Tennis", "Pickleball", "Swimming", "Trivia & Quizzes", "Badminton"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Early Mornings (6–8 AM)", "Weekends"],
        "avatar_emoji": "🎾",
        "avatar_color": "#10B981",
        "welcome_reply": "Awesome match! Do you prefer evening tennis or pickleball rallies after work?",
    },
    {
        "id": "demo_meera_cycling",
        "email": "meera@demo.afterphive.app",
        "name": "Meera Kulkarni",
        "city": "Pune · Koregaon Park",
        "bio": "20K sunset rides, weekend fort hikes, and indie book club meetups over pour-over coffee.",
        "hobbies": ["Cycling", "Hiking", "Book Club", "Coffee & Walk", "Evening Walk"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Weekday Evenings (5–9 PM)", "Early Mornings (6–8 AM)", "Weekends"],
        "avatar_emoji": "🚴",
        "avatar_color": "#8B5CF6",
        "welcome_reply": "Hey! Always looking for cycling & evening walk buddies — when do you usually head out?",
    },
    {
        "id": "demo_ishaan_cricket",
        "email": "ishaan@demo.afterphive.app",
        "name": "Ishaan Gill",
        "city": "Bengaluru · Whitefield",
        "bio": "Medium pacer looking for net practice or turf box cricket! Also play competitive FIFA/co-op games after 9 PM.",
        "hobbies": ["Cricket", "Football", "Badminton", "Co-op Gaming", "Table Tennis"],
        "skill_level": "Competitive",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "🏏",
        "avatar_color": "#F59E0B",
        "welcome_reply": "Let's play! Are you free for turf cricket or a quick badminton game after 6:30 PM?",
    },
    {
        "id": "demo_tanya_pickleball",
        "email": "tanya@demo.afterphive.app",
        "name": "Tanya Bhatia",
        "city": "Mumbai · Juhu",
        "bio": "Picked up pickleball & beach volleyball this year and totally hooked! Down for foodie walks post-game.",
        "hobbies": ["Pickleball", "Volleyball", "Foodie Walks", "Evening Walk", "Yoga"],
        "skill_level": "Beginner Friendly",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous"],
        "avatar_emoji": "🏓",
        "avatar_color": "#F43F5E",
        "welcome_reply": "Yay! Pickleball + street food walk after 6 PM sounds undefeated — when are you free?",
    },
    {
        "id": "demo_sid_tabletennis",
        "email": "siddharth@demo.afterphive.app",
        "name": "Siddharth Rao",
        "city": "Hyderabad · Jubilee Hills",
        "bio": "Fast table tennis rallies, pub trivia nights, and building fun weekend side projects at cafes.",
        "hobbies": ["Table Tennis", "Trivia & Quizzes", "Coding & Side Projects", "Chess", "Coffee & Walk"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "🏓",
        "avatar_color": "#6366F1",
        "welcome_reply": "Hey! Down for some table tennis games or a cafe chess/coding session after 6?",
    },
    {
        "id": "demo_kavya_yoga",
        "email": "kavya@demo.afterphive.app",
        "name": "Kavya Menon",
        "city": "Bengaluru · Malleswaram",
        "bio": "Sunset park yoga, rollerskating loops, and watercolor sketching on breezy evenings.",
        "hobbies": ["Yoga", "Skating", "Sketching & Art", "Evening Walk", "Swimming"],
        "skill_level": "Beginner Friendly",
        "availability": ["Weekday Evenings (5–9 PM)", "Early Mornings (6–8 AM)"],
        "avatar_emoji": "🧘",
        "avatar_color": "#14B8A6",
        "welcome_reply": "Hi! Would love to catch an evening park session or sunset walk together!",
    },
    {
        "id": "demo_nikhil_hoops",
        "email": "nikhil@demo.afterphive.app",
        "name": "Nikhil Chawla",
        "city": "Bengaluru · HSR Layout",
        "bio": "3v3 outdoor basketball at 6:30 PM, gym push/pull accountability buddy, and weekend volleyball!",
        "hobbies": ["Basketball", "Volleyball", "Gym Buddy", "Running", "Football"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "🏀",
        "avatar_color": "#EF4444",
        "welcome_reply": "Yo! We run 3v3 hoops and volleyball most evenings — let's team up this week!",
    },
    {
        "id": "demo_riya_boardgames",
        "email": "riya@demo.afterphive.app",
        "name": "Riya Sen",
        "city": "Bengaluru · Indiranagar",
        "bio": "Ticket to Ride, Wingspan & Codenames fan! Also love easy evening walks & discovering new taco/ramen spots.",
        "hobbies": ["Board Games", "Foodie Walks", "Coffee & Walk", "Trivia & Quizzes", "Evening Walk"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "🎲",
        "avatar_color": "#D946EF",
        "welcome_reply": "Hey! Board games or an evening foodie walk around Indiranagar soon?",
    },
    {
        "id": "demo_harsh_badminton",
        "email": "harsh@demo.afterphive.app",
        "name": "Harshvardhan Joshi",
        "city": "Ahmedabad · Prahlad Nagar",
        "bio": "Evening badminton & box cricket regular! Happy to split court bookings 50/50 — zero flake energy.",
        "hobbies": ["Badminton", "Cricket", "Pickleball", "Tennis", "Evening Walk"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous"],
        "avatar_emoji": "🏸",
        "avatar_color": "#22C55E",
        "welcome_reply": "Hey! Let's book an evening court this week — 6:30 or 7:30 PM better for you?",
    },
    {
        "id": "demo_aditi_photo",
        "email": "aditi@demo.afterphive.app",
        "name": "Aditi Banerjee",
        "city": "Mumbai · Colaba",
        "bio": "35mm film photowalks at golden hour, acoustic indie jams, and seaside evening walks.",
        "hobbies": ["Photography", "Guitar & Jamming", "Evening Walk", "Sketching & Art", "Coffee & Walk"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "📸",
        "avatar_color": "#F97316",
        "welcome_reply": "Hi! A golden-hour photowalk + coffee sounds amazing — what days are you free?",
    },
    {
        "id": "demo_karan_swim",
        "email": "karan@demo.afterphive.app",
        "name": "Karan Oberoi",
        "city": "Delhi · Vasant Kunj",
        "bio": "Lap swimming after work, weekend trail cycling, and friendly football kickabouts.",
        "hobbies": ["Swimming", "Cycling", "Football", "Running", "Gym Buddy"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Early Mornings (6–8 AM)", "Weekends"],
        "avatar_emoji": "🏊",
        "avatar_color": "#06B6D4",
        "welcome_reply": "Hey! Up for an evening workout, swim session, or weekend ride?",
    },
    {
        "id": "demo_neha_volleyball",
        "email": "neha.v@demo.afterphive.app",
        "name": "Neha Reddy",
        "city": "Hyderabad · Gachibowli",
        "bio": "6v6 court volleyball, doubles badminton, and weekend hiking trails! Beginner-friendly rallies always welcome.",
        "hobbies": ["Volleyball", "Badminton", "Hiking", "Running", "Cricket"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "🏐",
        "avatar_color": "#10B981",
        "welcome_reply": "Awesome! Do you want to join for volleyball or badminton after 6 PM?",
    },
    {
        "id": "demo_pranav_coding",
        "email": "pranav@demo.afterphive.app",
        "name": "Pranav Krishnan",
        "city": "Bengaluru · Koramangala",
        "bio": "Building indie apps at Third Wave after 5:30 PM, blitz chess boards, and co-op It Takes Two / Helldivers!",
        "hobbies": ["Coding & Side Projects", "Co-op Gaming", "Chess", "Coffee & Walk", "Table Tennis"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "💻",
        "avatar_color": "#3B82F6",
        "welcome_reply": "Hey! Down to co-work on side projects over coffee or play a few blitz chess games?",
    },
    {
        "id": "demo_simran_tennis",
        "email": "simran@demo.afterphive.app",
        "name": "Simran Kaur",
        "city": "Chandigarh · Sector 17",
        "bio": "Evening tennis & pickleball hitter! Also love book discussions and breezy 4K walks after dinner.",
        "hobbies": ["Tennis", "Pickleball", "Book Club", "Evening Walk", "Badminton"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "🎾",
        "avatar_color": "#EAB308",
        "welcome_reply": "Hi! Let's hit the tennis or pickleball court soon — what evenings work for you?",
    },
    {
        "id": "demo_rahul_cricket",
        "email": "rahul@demo.afterphive.app",
        "name": "Rahul Suryavanshi",
        "city": "Pune · Baner",
        "bio": "Wicketkeeper-batsman for 7v7 turf cricket! Also down for gym sessions and eveningbasketball shootarounds.",
        "hobbies": ["Cricket", "Basketball", "Gym Buddy", "Volleyball", "Football"],
        "skill_level": "Competitive",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "🏏",
        "avatar_color": "#2563EB",
        "welcome_reply": "Bro let's play! We have turf cricket and hoops happening this evening — you in?",
    },
    {
        "id": "demo_isha_jam",
        "email": "isha@demo.afterphive.app",
        "name": "Isha Chatterjee",
        "city": "Bengaluru · Indiranagar",
        "bio": "Ukulele & vocals jam sessions, park sketching, and relaxed rollerskating evenings with friends.",
        "hobbies": ["Guitar & Jamming", "Sketching & Art", "Skating", "Coffee & Walk", "Photography"],
        "skill_level": "Beginner Friendly",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "🎸",
        "avatar_color": "#EC4899",
        "welcome_reply": "Hey! Would love to jam or do a chill park sketch/coffee hangout after 5!",
    },
    {
        "id": "demo_varun_hike",
        "email": "varun@demo.afterphive.app",
        "name": "Varun Shetty",
        "city": "Bengaluru · Sadashivanagar",
        "bio": "Sunrise weekend treks, weekday 6 PM 5K runs, and doubles badminton! Always up for filter coffee after.",
        "hobbies": ["Hiking", "Running", "Badminton", "Cycling", "Swimming"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Early Mornings (6–8 AM)", "Weekends"],
        "avatar_emoji": "🥾",
        "avatar_color": "#059669",
        "welcome_reply": "Hey! Down for a weekday 5K/badminton game or a weekend morning hike?",
    },
    {
        "id": "demo_anya_foodie",
        "email": "anya@demo.afterphive.app",
        "name": "Anya D'Souza",
        "city": "Mumbai · Bandra",
        "bio": "Hunting the best momos & cold brew spots on evening walks, plus midweek trivia & board game nights!",
        "hobbies": ["Foodie Walks", "Trivia & Quizzes", "Board Games", "Evening Walk", "Pickleball"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "🍜",
        "avatar_color": "#F43F5E",
        "welcome_reply": "Hey! Ready for an after-work foodie walk, trivia night, or pickleball game?",
    },
    {
        "id": "demo_liam_toronto",
        "email": "liam@demo.afterphive.app",
        "name": "Liam Chen",
        "city": "Toronto · High Park",
        "bio": "After-work pickleball & badminton doubles near downtown, plus board game nights over craft coffee!",
        "hobbies": ["Pickleball", "Badminton", "Board Games", "Running", "Coffee & Walk"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "🏓",
        "avatar_color": "#0EA5E9",
        "welcome_reply": "Hey! Down for evening pickleball/badminton or a High Park walk this week?",
    },
    {
        "id": "demo_elena_sf",
        "email": "elena@demo.afterphive.app",
        "name": "Elena Martinez",
        "city": "San Francisco · Marina",
        "bio": "Sunset waterfront 5K runs, clay-court tennis, and building side projects at local cafes after 5!",
        "hobbies": ["Running", "Tennis", "Coding & Side Projects", "Hiking", "Evening Walk"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "🏃",
        "avatar_color": "#F97316",
        "welcome_reply": "Awesome match! Want to catch a sunset run, tennis hit, or cafe co-working session?",
    },
    {
        "id": "demo_oliver_london",
        "email": "oliver@demo.afterphive.app",
        "name": "Oliver Grant",
        "city": "London · Shoreditch",
        "bio": "5-a-side evening football, pub trivia Tuesdays, and acoustic guitar jamming on weekends.",
        "hobbies": ["Football", "Trivia & Quizzes", "Guitar & Jamming", "Cycling", "Coffee & Walk"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "⚽",
        "avatar_color": "#10B981",
        "welcome_reply": "Cheers! Up for 5-a-side football or trivia after work?",
    },
    {
        "id": "demo_chloe_nyc",
        "email": "chloe@demo.afterphive.app",
        "name": "Chloe Park",
        "city": "New York · Williamsburg",
        "bio": "Outdoor volleyball & pickleball along the river, film photography walks, and book club chats.",
        "hobbies": ["Volleyball", "Pickleball", "Photography", "Book Club", "Evening Walk"],
        "skill_level": "Beginner Friendly",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "🏐",
        "avatar_color": "#8B5CF6",
        "welcome_reply": "Hey! Down for an evening volleyball/pickleball rally or a golden-hour walk?",
    },
]

STARTER_GROUPS: List[Dict[str, Any]] = [
    {
        "id": "group_badminton_after5",
        "title": "After-5 Badminton Doubles Squad",
        "hobby": "Badminton",
        "emoji": "🏸",
        "city": "Bengaluru · Indiranagar",
        "description": "Casual & intermediate evening doubles! Drop in when you're free after 6 PM — we split courts evenly.",
        "next_session_text": "Today · 6:30 PM @ Smash Arena",
        "max_members": 18,
        "creator_id": "demo_aarav_badminton",
        "member_ids": [
            "demo_aarav_badminton",
            "demo_rohan_football",
            "demo_zara_pickleball",
            "demo_ananya_run",
            "demo_sana_volleyball",
            "demo_harsh_badminton",
        ],
        "seed_messages": [
            ("demo_aarav_badminton", "Booked 2 wooden courts for 6:30 PM tonight! Feather shuttles sorted 🏸"),
            ("demo_zara_pickleball", "Count me in! Bringing an extra racket in case anyone needs one."),
            ("demo_sana_volleyball", "Awesome, wrapping up work at 6 — see everyone at Court 2!"),
        ],
        "plan": {
            "hobby": "Badminton",
            "title": "Evening Doubles Rally (Court 2)",
            "when_text": "Today · 6:30 PM",
            "location_text": "Smash Arena, Court 2",
            "max_spots": 4,
            "rsvp_user_ids": ["demo_aarav_badminton", "demo_zara_pickleball", "demo_sana_volleyball"],
            "waitlist_user_ids": [],
        },
    },
    {
        "id": "group_evening_walk_club",
        "title": "6:15 PM Sunset Walk & Chai Crew",
        "hobby": "Evening Walk",
        "emoji": "🚶",
        "city": "Bengaluru · Cubbon / HSR",
        "description": "Unplug after work! 45-min breezy walk followed by chai or filter coffee. Solo newcomers super welcome.",
        "next_session_text": "Daily · 6:15 PM @ Park Gate",
        "max_members": 25,
        "creator_id": "demo_maya_walk",
        "member_ids": [
            "demo_maya_walk",
            "demo_aarav_badminton",
            "demo_priya_chess",
            "demo_ananya_run",
            "demo_riya_boardgames",
        ],
        "seed_messages": [
            ("demo_maya_walk", "Weather looks amazing this evening — meeting near the main arch at 6:15 PM for an easy 4K loop!"),
            ("demo_priya_chess", "Joining! Definitely down for ginger chai afterwards."),
        ],
        "plan": {
            "hobby": "Evening Walk",
            "title": "Sunset 4K Park Loop + Chai",
            "when_text": "Today · 6:15 PM",
            "location_text": "Central Park Main Arch",
            "rsvp_user_ids": ["demo_maya_walk", "demo_priya_chess", "demo_ananya_run"],
        },
    },
    {
        "id": "group_turf_football_5v5",
        "title": "Midweek 5v5 Turf Football",
        "hobby": "Football",
        "emoji": "⚽",
        "city": "Mumbai · Bandra / Powai",
        "description": "Friendly 5v5 & 6v6 under the floodlights! No ego, crisp passing, need 2–3 more players every week.",
        "next_session_text": "Today · 7:30 PM @ SkyTurf",
        "max_members": 18,
        "creator_id": "demo_rohan_football",
        "member_ids": [
            "demo_rohan_football",
            "demo_dev_hoops",
            "demo_vikram_cricket",
            "demo_ishaan_cricket",
            "demo_karan_swim",
        ],
        "seed_messages": [
            ("demo_rohan_football", "Floodlight turf slot locked for 7:30 PM! Bibs and match ball in my trunk ⚽"),
            ("demo_vikram_cricket", "In! Got 2 keepers so we can rotate every 10 mins."),
        ],
        "plan": {
            "hobby": "Football",
            "title": "5v5 Floodlight Turf Kickoff",
            "when_text": "Today · 7:30 PM",
            "location_text": "SkyTurf Rooftop Arena",
            "max_spots": 10,
            "rsvp_user_ids": ["demo_rohan_football", "demo_vikram_cricket", "demo_karan_swim"],
            "waitlist_user_ids": [],
        },
    },
    {
        "id": "group_chess_boardgames",
        "title": "Board Games & Cafe Chess Night",
        "hobby": "Board Games",
        "emoji": "🎲",
        "city": "Bengaluru · Koramangala",
        "description": "Catan, Codenames, Wingspan & rapid chess boards over iced coffee. Bring a game or just show up!",
        "next_session_text": "Fri · 6:45 PM @ BoardCafe",
        "max_members": 16,
        "creator_id": "demo_priya_chess",
        "member_ids": [
            "demo_priya_chess",
            "demo_maya_walk",
            "demo_riya_boardgames",
            "demo_sid_tabletennis",
            "demo_pranav_coding",
        ],
        "seed_messages": [
            ("demo_priya_chess", "Bringing Catan, Codenames & two tournament chess boards this evening!"),
            ("demo_riya_boardgames", "Yay! Bringing Splendor too — reserved the big corner table."),
        ],
        "plan": {
            "hobby": "Board Games",
            "title": "Catan, Codenames & Rapid Chess",
            "when_text": "Fri · 6:45 PM",
            "location_text": "Dice & Brew Cafe, 4th Block",
            "max_spots": 6,
            "rsvp_user_ids": ["demo_priya_chess", "demo_riya_boardgames", "demo_pranav_coding"],
            "waitlist_user_ids": [],
        },
    },
    {
        "id": "group_pickleball_socials",
        "title": "After-Work Pickleball Socials",
        "hobby": "Pickleball",
        "emoji": "🏓",
        "city": "Bengaluru · Indiranagar",
        "description": "Beginner-friendly & intermediate round-robin doubles! Extra paddles available for first-timers.",
        "next_session_text": "Today · 7:00 PM @ Dink Club",
        "max_members": 16,
        "creator_id": "demo_zara_pickleball",
        "member_ids": [
            "demo_zara_pickleball",
            "demo_aarav_badminton",
            "demo_arjun_tennis",
            "demo_tanya_pickleball",
            "demo_simran_tennis",
        ],
        "seed_messages": [
            ("demo_zara_pickleball", "Got 2 outdoor pickleball courts at 7 PM! Extra paddles in my bag if you're new 🏓"),
            ("demo_arjun_tennis", "Stoked! Round-robin kings-court format worked super well last time."),
        ],
        "plan": {
            "hobby": "Pickleball",
            "title": "7 PM Round-Robin Doubles",
            "when_text": "Today · 7:00 PM",
            "location_text": "The Dink Courts, 100ft Road",
            "max_spots": 8,
            "rsvp_user_ids": ["demo_zara_pickleball", "demo_arjun_tennis", "demo_tanya_pickleball"],
            "waitlist_user_ids": [],
        },
    },
    {
        "id": "group_box_cricket_7v7",
        "title": "Floodlight Box Cricket 7v7",
        "hobby": "Cricket",
        "emoji": "🏏",
        "city": "Mumbai & Bengaluru Turf Crew",
        "description": "Fast 8-over box cricket matches after 7 PM! All-rounders, keepers, and casual hitters welcome.",
        "next_session_text": "Tomorrow · 7:30 PM @ PlayArena",
        "max_members": 20,
        "creator_id": "demo_vikram_cricket",
        "member_ids": [
            "demo_vikram_cricket",
            "demo_ishaan_cricket",
            "demo_rahul_cricket",
            "demo_harsh_badminton",
            "demo_rohan_football",
        ],
        "seed_messages": [
            ("demo_vikram_cricket", "Booked a 90-min box cricket slot for tomorrow 7:30 PM! Need 3 more for full 7v7 🏏"),
            ("demo_ishaan_cricket", "I'm in! Bringing fresh tennis balls and two bats."),
        ],
        "plan": {
            "hobby": "Cricket",
            "title": "7v7 Floodlight Box Cricket (3 Matches)",
            "when_text": "Tomorrow · 7:30 PM",
            "location_text": "PlayArena Turf Pitch 1",
            "max_spots": 14,
            "rsvp_user_ids": ["demo_vikram_cricket", "demo_ishaan_cricket", "demo_rahul_cricket"],
            "waitlist_user_ids": [],
        },
    },
    {
        "id": "group_sunset_volleyball",
        "title": "Evening Court & Sand Volleyball",
        "hobby": "Volleyball",
        "emoji": "🏐",
        "city": "Bengaluru · JP Nagar / HSR",
        "description": "Fun 6v6 evening volleyball rallies! Super welcoming group — we warm up for 15 mins then play 3 sets.",
        "next_session_text": "Today · 6:15 PM @ SportsPark",
        "max_members": 18,
        "creator_id": "demo_sana_volleyball",
        "member_ids": [
            "demo_sana_volleyball",
            "demo_neha_volleyball",
            "demo_vikram_cricket",
            "demo_nikhil_hoops",
            "demo_tanya_pickleball",
        ],
        "seed_messages": [
            ("demo_sana_volleyball", "Net is set up for 6:15 PM today! Lights stay on till 8:30 PM 🏐"),
            ("demo_neha_volleyball", "On my way! Let's run 3 sets tonight."),
        ],
        "plan": {
            "hobby": "Volleyball",
            "title": "6v6 Evening Volleyball Sets",
            "when_text": "Today · 6:15 PM",
            "location_text": "HSR Community Volleyball Court",
            "max_spots": 12,
            "rsvp_user_ids": ["demo_sana_volleyball", "demo_neha_volleyball", "demo_nikhil_hoops"],
            "waitlist_user_ids": [],
        },
    },
    {
        "id": "group_easy_5k_run_club",
        "title": "After-Work Easy 5K & Cold Brew",
        "hobby": "Running",
        "emoji": "🏃",
        "city": "Bengaluru · Cubbon Park",
        "description": "Conversational 6:15/km pace — nobody gets left behind! Stretch + iced coffee hangout post-run.",
        "next_session_text": "Wed & Sat · 6:20 PM",
        "max_members": 30,
        "creator_id": "demo_ananya_run",
        "member_ids": [
            "demo_ananya_run",
            "demo_kabir_guitar",
            "demo_varun_hike",
            "demo_nikhil_hoops",
        ],
        "seed_messages": [
            ("demo_ananya_run", "Doing our flat 5K loop at 6:20 PM — super chill conversational pace!"),
            ("demo_varun_hike", "See you at the bandstand!"),
        ],
        "plan": {
            "hobby": "Running",
            "title": "Easy-Pace 5K Loop + Cold Brew",
            "when_text": "Wed · 6:20 PM",
            "location_text": "Park Bandstand Steps",
            "rsvp_user_ids": ["demo_ananya_run", "demo_varun_hike"],
        },
    },
    {
        "id": "group_sunset_3v3_hoops",
        "title": "Half-Court 3v3 Sunset Hoops",
        "hobby": "Basketball",
        "emoji": "🏀",
        "city": "HSR & Navrangpura Courts",
        "description": "Pickup 3v3 & 4v4 games to 15! Good defense, zero attitude, water cooler chats between runs.",
        "next_session_text": "Today · 6:30 PM @ Outdoor Court",
        "max_members": 16,
        "creator_id": "demo_nikhil_hoops",
        "member_ids": [
            "demo_nikhil_hoops",
            "demo_dev_hoops",
            "demo_rahul_cricket",
        ],
        "seed_messages": [
            ("demo_nikhil_hoops", "Pulling up to the outdoor court at 6:30 PM with an indoor/outdoor Spalding 🏀"),
            ("demo_dev_hoops", "Bet, let's run winners-stay 3v3!"),
        ],
        "plan": {
            "hobby": "Basketball",
            "title": "Pickup 3v3 Sunset Runs",
            "when_text": "Today · 6:30 PM",
            "location_text": "Sector 2 Floodlight Court",
            "max_spots": 6,
            "rsvp_user_ids": ["demo_nikhil_hoops", "demo_dev_hoops"],
            "waitlist_user_ids": [],
        },
    },
    {
        "id": "group_acoustic_jam_sketch",
        "title": "Acoustic Jam, Sketch & Coffee Circle",
        "hobby": "Guitar & Jamming",
        "emoji": "🎸",
        "city": "Indiranagar & Bandra",
        "description": "Bring an acoustic guitar, ukulele, sketchbook, or camera — low-key creative unwind after 6 PM!",
        "next_session_text": "Thu · 6:30 PM @ Courtyard Cafe",
        "max_members": 20,
        "creator_id": "demo_isha_jam",
        "member_ids": [
            "demo_isha_jam",
            "demo_kabir_guitar",
            "demo_aditi_photo",
            "demo_kavya_yoga",
        ],
        "seed_messages": [
            ("demo_isha_jam", "Bringing my ukulele, extra shaker, and watercolor pad to the courtyard cafe at 6:30!"),
            ("demo_kabir_guitar", "Awesome, bringing my acoustic — let's jam some indie classics 🎸"),
        ],
        "plan": {
            "hobby": "Guitar & Jamming",
            "title": "Courtyard Acoustic Jam & Sketch",
            "when_text": "Thu · 6:30 PM",
            "location_text": "Banyan Courtyard Cafe",
            "rsvp_user_ids": ["demo_isha_jam", "demo_kabir_guitar", "demo_aditi_photo"],
        },
    },
]


def is_demo_seeding_enabled() -> bool:
    return (os.getenv("SEED_DEMO_PROFILES") or "true").strip().lower() != "false"


_FREE_TONIGHT_DEMO_FLARES: Dict[str, str] = {
    "demo_aarav_badminton": "Down for Badminton doubles or 5K walk tonight in Indiranagar",
    "demo_zara_pickleball": "Looking for 2 more for Pickleball round-robin tonight @ 7 PM",
    "demo_rohan_football": "Need 2 players for 5v5 floodlight turf tonight in Bandra",
    "demo_riya_boardgames": "Free tonight for Codenames / Wingspan + iced coffee",
    "demo_elena_sf": "Free for an easy sunset waterfront 5K run tonight",
}

_GROUP_SCHEDULE_OFFSETS_MINUTES: List[int] = [
    95,    # group_badminton_after5 -> Tonight in ~1.5h
    75,    # group_evening_walk_club -> Tonight in ~1h 15m
    155,   # group_turf_football_5v5 -> Tonight in ~2.5h
    1440,  # group_chess_boardgames -> Tomorrow evening
    125,   # group_pickleball_socials -> Tonight in ~2h
    1500,  # group_box_cricket_7v7 -> Tomorrow evening
    80,    # group_sunset_volleyball -> Tonight in ~1h 20m
    2880,  # group_easy_5k_run_club -> 2 days out
    110,   # group_sunset_3v3_hoops -> Tonight in ~1h 50m
    2940,  # group_acoustic_jam_sketch -> 2 days out
]

_GROUP_RECURRENCE_RULES: Dict[str, str] = {
    "group_badminton_after5": "Tue, Thu & Sat",
    "group_evening_walk_club": "Weekdays",
    "group_turf_football_5v5": "Wed & Fri",
    "group_chess_boardgames": "Fridays",
    "group_pickleball_socials": "Mon, Wed & Fri",
    "group_box_cricket_7v7": "Thu & Sun",
    "group_sunset_volleyball": "Tue & Fri",
    "group_easy_5k_run_club": "Wed & Sat",
    "group_sunset_3v3_hoops": "Mon & Thu",
    "group_acoustic_jam_sketch": "Thursdays",
}


async def seed_starter_community_if_enabled() -> None:
    if not is_demo_seeding_enabled():
        return

    base_dt = datetime.now(timezone.utc)
    now_iso = base_dt.isoformat()
    public_share_base = (
        os.getenv("PUBLIC_SHARE_BASE_URL") or "https://afterphive-backend.onrender.com"
    ).strip().rstrip("/")
    profiles_by_id = {p["id"]: p for p in STARTER_PROFILES}

    seeded_users = 0
    for p_idx, profile in enumerate(STARTER_PROFILES):
        norm_city = normalize_city_display(profile["city"])
        geo_fields = build_city_geo_fields(norm_city)
        clean_hobbies = clean_hobby_list(profile["hobbies"])

        # Give realistic Show-Up reliability history (with a few newcomers at 0)
        if p_idx % 9 == 8:
            verified_meetups = 0
            show_ups = 0
        else:
            verified_meetups = 4 + ((p_idx * 3) % 13)
            show_ups = verified_meetups if p_idx % 4 != 3 else max(1, verified_meetups - 1)

        flare_note = _FREE_TONIGHT_DEMO_FLARES.get(profile["id"], "")
        flare_until = (base_dt + timedelta(hours=6)).isoformat() if flare_note else ""

        existing = await users_collection.find_one({"id": profile["id"]})
        if not existing:
            doc = {
                "_id": profile["id"],
                "id": profile["id"],
                "email": profile["email"],
                "password_hash": "",
                "name": profile["name"],
                "city": norm_city,
                **geo_fields,
                "bio": profile["bio"],
                "hobbies": clean_hobbies,
                "photos": [],
                "skill_level": profile["skill_level"],
                "availability": profile["availability"],
                "looking_for": ["1-on-1 Buddy", "Group Squads"],
                "avatar_emoji": profile["avatar_emoji"],
                "avatar_color": profile["avatar_color"],
                "welcome_reply": profile["welcome_reply"],
                "verified_meetups_count": verified_meetups,
                "show_up_count": show_ups,
                "free_tonight_text": flare_note,
                "free_tonight_until": flare_until,
                "onboarding_completed": True,
                "is_guest": False,
                "is_demo": True,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            await users_collection.insert_one(doc)
            seeded_users += 1
        else:
            # Refresh GeoJSON coordinates, reliability counts & active Tonight flares on existing Atlas docs
            demo_updates: Dict[str, Any] = {
                "city": norm_city,
                **geo_fields,
                "hobbies": clean_hobbies,
            }
            if "verified_meetups_count" not in existing:
                demo_updates["verified_meetups_count"] = verified_meetups
                demo_updates["show_up_count"] = show_ups
            if flare_note:
                demo_updates["free_tonight_text"] = flare_note
                demo_updates["free_tonight_until"] = flare_until
            await users_collection.update_one({"id": profile["id"]}, {"$set": demo_updates})

    seeded_groups = 0
    for grp_idx, grp in enumerate(STARTER_GROUPS):
        existing_grp = await conversations_collection.find_one({"id": grp["id"]})
        seed_msgs = grp.get("seed_messages") or []
        last_text = seed_msgs[-1][1] if seed_msgs else grp["description"]
        grp_time = (base_dt - timedelta(minutes=(len(STARTER_GROUPS) - grp_idx) * 3)).isoformat()

        offset_mins = _GROUP_SCHEDULE_OFFSETS_MINUTES[grp_idx % len(_GROUP_SCHEDULE_OFFSETS_MINUTES)]
        starts_at_dt = (base_dt + timedelta(minutes=offset_mins)).replace(second=0, microsecond=0)
        # Snap minutes to clean quarter-hour (00, 15, 30, 45)
        snapped_minute = (starts_at_dt.minute // 15) * 15
        starts_at_dt = starts_at_dt.replace(minute=snapped_minute)
        starts_at_iso = starts_at_dt.isoformat()

        plan_cfg = grp.get("plan") or {}
        venue_name = str(plan_cfg.get("location_text") or "").strip()
        if not venue_name and "@" in grp.get("next_session_text", ""):
            venue_name = grp["next_session_text"].split("@", 1)[1].strip()
        recurrence_rule = _GROUP_RECURRENCE_RULES.get(grp["id"], "Weekdays")
        norm_grp_city = normalize_city_display(grp["city"])
        short_code = f"gp{grp_idx + 1:02d}af5v"
        share_url = f"{public_share_base}/plan/{short_code}"

        if not existing_grp:
            conv_doc = {
                "_id": grp["id"],
                "id": grp["id"],
                "type": "group",
                "is_public": True,
                "is_demo": True,
                "title": grp["title"],
                "hobby": grp["hobby"],
                "emoji": grp["emoji"],
                "city": norm_grp_city,
                "description": grp["description"],
                "next_session_text": grp["next_session_text"],
                "starts_at": starts_at_iso,
                "recurrence_rule": recurrence_rule,
                "venue_name": venue_name,
                "max_members": grp["max_members"],
                "creator_id": grp["creator_id"],
                "member_ids": list(grp["member_ids"]),
                "last_message_text": last_text,
                "last_message_at": grp_time,
                "created_at": grp_time,
                "updated_at": grp_time,
            }
            await conversations_collection.insert_one(conv_doc)
            seeded_groups += 1
        else:
            # Keep demo squad schedules fresh and structured instead of rotting on literal 'Today · 6:30 PM'
            await conversations_collection.update_one(
                {"id": grp["id"]},
                {
                    "$set": {
                        "city": norm_grp_city,
                        "starts_at": starts_at_iso,
                        "recurrence_rule": recurrence_rule,
                        "venue_name": venue_name,
                    }
                },
            )

        for m_idx, (sender_id, text) in enumerate(seed_msgs):
            msg_id = f"msg_{grp['id']}_seed_{m_idx}"
            if not await messages_collection.find_one({"id": msg_id}):
                sender = profiles_by_id.get(sender_id, STARTER_PROFILES[0])
                msg_ts = (base_dt - timedelta(minutes=30 - m_idx * 4)).isoformat()
                await messages_collection.insert_one(
                    {
                        "_id": msg_id,
                        "id": msg_id,
                        "conversation_id": grp["id"],
                        "sender_id": sender["id"],
                        "sender_name": sender["name"],
                        "sender_emoji": sender["avatar_emoji"],
                        "message_type": "text",
                        "text": text,
                        "plan": None,
                        "created_at": msg_ts,
                    }
                )

        if grp.get("plan"):
            plan_msg_id = f"msg_{grp['id']}_plan"
            creator = profiles_by_id.get(grp["creator_id"], STARTER_PROFILES[0])
            plan_payload = dict(grp["plan"])
            plan_payload.setdefault("emoji", emoji_for_hobby(plan_payload.get("hobby") or grp["hobby"]))
            plan_payload.setdefault("waitlist_user_ids", [])
            plan_payload["starts_at"] = starts_at_iso
            plan_payload["short_code"] = short_code
            plan_payload["share_url"] = share_url
            plan_payload.setdefault("skill_tag", creator.get("skill_level") or "All Levels")
            plan_payload.setdefault("vouched_user_ids", [])
            plan_payload.setdefault("vouched_by_user_ids", [])

            existing_plan_msg = await messages_collection.find_one({"id": plan_msg_id})
            if not existing_plan_msg:
                plan_ts = (base_dt - timedelta(minutes=5)).isoformat()
                await messages_collection.insert_one(
                    {
                        "_id": plan_msg_id,
                        "id": plan_msg_id,
                        "conversation_id": grp["id"],
                        "sender_id": creator["id"],
                        "sender_name": creator["name"],
                        "sender_emoji": creator["avatar_emoji"],
                        "message_type": "plan",
                        "text": f"📅 {plan_payload['title']}",
                        "plan": plan_payload,
                        "created_at": plan_ts,
                    }
                )
            elif isinstance(existing_plan_msg.get("plan"), dict):
                updated_plan = dict(existing_plan_msg["plan"])
                updated_plan["starts_at"] = starts_at_iso
                updated_plan["short_code"] = short_code
                updated_plan["share_url"] = share_url
                if "max_spots" not in updated_plan and plan_payload.get("max_spots"):
                    updated_plan["max_spots"] = plan_payload["max_spots"]
                updated_plan.setdefault("waitlist_user_ids", [])
                updated_plan.setdefault("vouched_user_ids", [])
                updated_plan.setdefault("vouched_by_user_ids", [])
                await messages_collection.update_one(
                    {"id": plan_msg_id},
                    {"$set": {"plan": updated_plan}},
                )

    if seeded_users or seeded_groups:
        logger.info(
            f"Seeded AfterPhive starter community ({seeded_users} new hobby profiles, {seeded_groups} new public squads)."
        )


async def ensure_starter_likes_for_user(user: Dict[str, Any]) -> None:
    """
    Consent-safe pre-launch demo experience (active while SEED_DEMO_PROFILES != 'false'):
    1. Ensures the 32 demo profiles & 10 public squads exist.
    2. Seeds up to 3 incoming 'Play Invites' requiring the user's explicit opt-in swipe/accept.
    3. NEVER silently pre-populates un-matched strangers into the user's matches or group invites!
    """
    if not is_demo_seeding_enabled() or user.get("is_demo"):
        return

    uid = str(user.get("id") or "")
    if not uid or user.get("is_guest"):
        return

    demo_count = await users_collection.count_documents({"is_demo": True})
    if demo_count < len(STARTER_PROFILES):
        await seed_starter_community_if_enabled()

    my_hobbies_raw = [str(h) for h in (user.get("hobbies") or []) if str(h).strip()]
    my_hobbies = {h.lower() for h in my_hobbies_raw}

    demos = await users_collection.find({"is_demo": True}).to_list(length=50)
    if not demos:
        return

    my_swipes = await swipes_collection.find({"swiper_id": uid}).to_list(length=200)
    already_swiped_ids = {str(s.get("target_id")) for s in my_swipes}

    ranked = sorted(
        demos,
        key=lambda d: (
            len(my_hobbies.intersection({h.lower() for h in (d.get("hobbies") or [])})),
            str(d.get("id") or ""),
        ),
        reverse=True,
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    existing_demo_incoming = await swipes_collection.count_documents(
        {"target_id": uid, "swiper_id": {"$in": [str(d["id"]) for d in demos]}}
    )
    if existing_demo_incoming < 3:
        needed = 3 - existing_demo_incoming
        candidates = [d for d in ranked if str(d["id"]) not in already_swiped_ids]
        invite_targets = candidates[2 : 2 + needed] if len(candidates) > 5 else candidates[:needed]
        note_templates = [
            "Hey! Saw we're both into {focus} — down for a session after 6 PM?",
            "Always looking for a solid {focus} buddy after work! Free this week?",
            "Hey there! Would love to team up for {focus} sometime after 5:30 PM.",
        ]
        for idx, demo in enumerate(invite_targets):
            demo_id = str(demo["id"])
            shared = [h for h in (demo.get("hobbies") or []) if h.lower() in my_hobbies]
            focus = shared[0] if shared else (demo.get("hobbies") or ["Evening Walk"])[0]
            swipe_id = f"sw_{demo_id}_{uid}"
            await swipes_collection.update_one(
                {"swiper_id": demo_id, "target_id": uid},
                {
                    "$setOnInsert": {
                        "_id": swipe_id,
                        "id": swipe_id,
                        "swiper_id": demo_id,
                        "target_id": uid,
                        "action": "spark",
                        "note": note_templates[idx % len(note_templates)].format(focus=focus),
                        "hobby_focus": focus,
                        "created_at": now_iso,
                    }
                },
                upsert=True,
            )


async def reset_demo_swipes_for_user(
    user: Dict[str, Any],
    cycle_start_utc: Optional[datetime] = None,
) -> Dict[str, int]:
    """
    Testing helper while SEED_DEMO_PROFILES is active:
    Clears a user's un-matched swipes on demo profiles (preserving active 1-on-1 matches)
    and calculates only the demo likes spent in the active cycle so likes spent on real users
    can never be refunded/bypassed.
    """
    uid = str(user.get("id") or "")
    if not uid or user.get("is_guest"):
        return {"restored_count": 0, "refunded_demo_likes": 0}

    demos = await users_collection.find({"is_demo": True}).to_list(length=100)
    demo_id_set = {str(d["id"]) for d in demos}
    if not demo_id_set:
        return {"restored_count": 0, "refunded_demo_likes": 0}

    active_matches = await matches_collection.find({"user_ids": uid}).to_list(length=200)
    matched_partner_ids = {
        str(pid)
        for m in active_matches
        for pid in (m.get("user_ids") or [])
        if str(pid) != uid
    }
    eligible_demo_ids = list(demo_id_set - matched_partner_ids)
    if not eligible_demo_ids:
        return {"restored_count": 0, "refunded_demo_likes": 0}

    existing_demo_swipes = await swipes_collection.find(
        {"swiper_id": uid, "target_id": {"$in": eligible_demo_ids}}
    ).to_list(length=200)

    refunded_demo_likes = 0
    for sw in existing_demo_swipes:
        if sw.get("action") in ("like", "spark") and not sw.get("is_invite_accept") and not sw.get("is_starter_seed"):
            if cycle_start_utc is not None:
                raw_ts = str(sw.get("created_at") or "").strip()
                try:
                    dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    if dt.astimezone(timezone.utc) >= cycle_start_utc:
                        refunded_demo_likes += 1
                except Exception:
                    pass
            else:
                refunded_demo_likes += 1

    res = await swipes_collection.delete_many(
        {"swiper_id": uid, "target_id": {"$in": eligible_demo_ids}}
    )
    return {
        "restored_count": res.deleted_count,
        "refunded_demo_likes": refunded_demo_likes,
    }
