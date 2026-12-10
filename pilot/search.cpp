#include <algorithm>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <random>
#include <vector>

using namespace std;
// Flow and warehouse capacities are measured in hundredths of one unit.
constexpr int truck = 5000;
int vehicles(int x) { return (x + truck - 1) / truck; }
struct Piece { int s, t, volume, hub; };

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    mt19937 rng(stoul(argv[1]));
    const int passes = stoi(argv[2]);
    int n, count;
    cin >> n >> count;
    vector<int> free_cap(n), load(n*n);
    vector<double> fee(n), price(n*n);
    for (int h = 0; h < n; ++h) cin >> fee[h] >> free_cap[h];
    for (auto& c: price) cin >> c;
    vector<Piece> pieces;
    for (int k = 0; k < count; ++k) {
        int s,t,q;
        cin >> s >> t >> q;
        load[s*n+t] += q;
        if (q % truck) pieces.push_back({s,t,q % truck,-1});
        if (q >= truck) pieces.push_back({s,t,q-q%truck,-1});
    }
    auto change = [&](const Piece& p, int q) {
        if (p.hub < 0) load[p.s*n+p.t] += q;
        else {
            load[p.s*n+p.hub] += q;
            load[p.hub*n+p.t] += q;
            free_cap[p.hub] -= q;
        }
    };
    auto extra = [&](int e,int q) {
        return price[e]*(vehicles(load[e]+q)-vehicles(load[e]));
    };
    vector<int> order(pieces.size());
    iota(order.begin(),order.end(),0);
    shuffle(order.begin(),order.end(),rng);
    stable_sort(order.begin(),order.end(),[&](int a,int b) {
        const auto &p=pieces[a], &r=pieces[b];
        return price[p.s*n+p.t]/p.volume > price[r.s*n+r.t]/r.volume;
    });
    for (int pass=0; pass<passes; ++pass) {
        if (pass) shuffle(order.begin(),order.end(),rng);
        int changes=0;
        for (int i: order) {
            Piece &p=pieces[i];
            const int q=p.volume, direct=p.s*n+p.t;
            change(p,-q);
            int best=p.hub;
            auto hub_cost=[&](int h) {
                return extra(p.s*n+h,q)+extra(h*n+p.t,q)+q*fee[h]/100;
            };
            double best_cost=best<0 ? extra(direct,q) : hub_cost(best);
            auto consider=[&](int h,double cost) {
                if (cost < best_cost-1e-8) { best=h; best_cost=cost; }
            };
            consider(-1,extra(direct,q));
            for (int h=0;h<n;++h)
                if (h!=p.s && h!=p.t && free_cap[h]>=q)
                    consider(h,hub_cost(h));
            changes += best!=p.hub;
            p.hub=best;
            change(p,q);
        }
        if (!changes) break;
    }
    // Repack one origin-destination pair at a time. Removing its old routing
    // reveals the exact residual capacity offered by all other commodities.
    vector<vector<Piece>> routes(n*n);
    vector<int> requests;
    for (auto p:pieces) {
        const int e=p.s*n+p.t;
        if (routes[e].empty()) requests.push_back(e);
        routes[e].push_back(p);
    }
    auto marginal=[&](Piece p) {
        if (p.hub<0) return extra(p.s*n+p.t,p.volume);
        return extra(p.s*n+p.hub,p.volume)+extra(p.hub*n+p.t,p.volume)
               +fee[p.hub]*p.volume/100;
    };
    auto slack=[&](int e) { return vehicles(load[e])*truck-load[e]; };
    for (int pass=0; pass<passes; ++pass) {
        shuffle(requests.begin(),requests.end(),rng);
        int changes=0;
        for (int e:requests) {
            int remaining=0;
            double saved=0, spent=0;
            for (auto p:routes[e]) {
                change(p,-p.volume);
                saved+=marginal(p);
                remaining+=p.volume;
            }
            int s=e/n,t=e%n;
            vector<Piece> proposed;
            while (remaining>0 && spent<saved) {
                Piece best{s,t,remaining,-1};
                double rate=marginal(best)/remaining;
                auto consider=[&](int h,int q) {
                    if (q<=0) return;
                    Piece candidate{s,t,q,h};
                    double r=marginal(candidate)/q;
                    if (r<rate-1e-10 || (abs(r-rate)<1e-10 && q>best.volume)) {
                        best=candidate;
                        rate=r;
                    }
                };
                consider(-1,min(slack(e),remaining));
                consider(-1,remaining-(remaining-min(slack(e),remaining))%truck);
                for (int h=0; h<n; ++h) {
                    if (h==s || h==t || !free_cap[h]) continue;
                    int limit=min(remaining,free_cap[h]);
                    consider(h,limit);
                    for (int residual:{slack(s*n+h),slack(h*n+t)}) {
                        consider(h,min(limit,residual));
                        if (limit>residual) consider(h,limit-(limit-residual)%truck);
                    }
                }
                spent+=marginal(best);
                change(best,best.volume);
                remaining-=best.volume;
                proposed.push_back(best);
            }
            if (!remaining && spent<saved-1e-8) {
                routes[e]=move(proposed);
                ++changes;
            } else {
                for (auto p:proposed) change(p,-p.volume);
                for (auto p:routes[e]) change(p,p.volume);
            }
        }
        if (!changes) break;
    }
    pieces.clear();
    for (auto& route:routes) pieces.insert(pieces.end(),route.begin(),route.end());
    cout<<"src,dst,volume,path_nodes\n"<<fixed<<setprecision(2);
    for (auto p:pieces) {
        cout<<p.s<<','<<p.t<<','<<p.volume/100.0<<",\"["<<p.s<<", ";
        if (p.hub>=0) cout<<p.hub<<", ";
        cout<<p.t<<"]\"\n";
    }
}
