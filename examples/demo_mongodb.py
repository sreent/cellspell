# %% [markdown]
# # 🔮 cellspell — MongoDB Demo
#
# Demonstrating the `%%mongodb` spell. The cell magic accepts mongosh-style
# syntax: trailing commas, `ISODate(...)`, `ObjectId(...)`, JS comments — all
# translated to MongoDB Extended JSON v2 before parsing.
#
# ## Setup

# %%
# !pip install cellspell[mongodb] -q     # Uncomment to install

# %%
%load_ext cellspell

# %% [markdown]
# ## Connect (optional)
#
# Without a connection, `%%mongodb` still parses the cell and prints the
# parsed call — useful for syntax-checking. With a connection, the call is
# executed against the configured database.

# %%
# %mongo_connect mongodb://localhost:27017/films

# %%
# %mongo_info

# %% [markdown]
# ## Insert a film
#
# This is the cell that previously failed with a parse error in strict JSON
# mode (trailing commas, `ISODate(...)`). The lenient parser now accepts it.

# %%
%%mongodb
db.films.insert({
    "title": "Star Trek Into Darkness",
    "year": 2013,
    "genre": [
        "Action",
        "Adventure",
        "Sci-Fi",
    ],
    "actors": [
        "Pine, Chris",
        "Quinto, Zachary",
        "Saldana, Zoe",
    ],
    "releases": [
        {
            "country": "USA",
            "date": ISODate("2013-05-17"),
            "prerelease": true
        },
        {
            "country": "Germany",
            "date": ISODate("2013-05-02"),
            "prerelease": false
        }
    ]
})

# %% [markdown]
# ## Find queries

# %%
%%mongodb
db.films.find({ "genre": { "$in": ["Sci-Fi"] } })

# %%
%%mongodb
db.films.findOne({ "title": "Star Trek Into Darkness" })

# %% [markdown]
# ## Helpers
#
# `ObjectId(...)`, `NumberLong(...)`, and `NumberDecimal(...)` are translated
# to their Extended JSON forms.

# %%
%%mongodb
db.films.find({ "_id": ObjectId("507f1f77bcf86cd799439011") })

# %%
%%mongodb
db.films.find({ "views": { "$gt": NumberLong("9000000000") } })
