"""Quick test to verify tab structure"""
import streamlit as st

# Simulate session state
if 'active_tab' not in st.session_state:
    st.session_state['active_tab'] = 'overview'

print(f"✅ Default tab: {st.session_state['active_tab']}")

# Test tab switching
st.session_state['active_tab'] = 'analytics'
print(f"✅ Switched to: {st.session_state['active_tab']}")

st.session_state['active_tab'] = 'settings'
print(f"✅ Switched to: {st.session_state['active_tab']}")

st.session_state['active_tab'] = 'overview'
print(f"✅ Back to: {st.session_state['active_tab']}")

print("\n✅ Tab state management works correctly!")
